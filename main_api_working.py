import os
import subprocess
import requests
import shutil
import re
from uuid import uuid4
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import List, Optional
from PIL import Image
from pydub.utils import mediainfo

load_dotenv()  # reads .env in the project root, if present

from language_detector import detect_language
from tts_engine import synthesize as tts_synthesize
from subtitle_generator import create_subtitle_image, write_srt, write_vtt

app = FastAPI()
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = "assets/key.json"

# CONFIG
WIDTH, HEIGHT = 720, 1280
LOGO_HEIGHT = 100  # Increased height for larger logo above the frame
OUTPUT = "uploads/video"
os.makedirs(OUTPUT, exist_ok=True)

class ContentItem(BaseModel):
    type: str
    url: str
    text: str
    overlay_url: Optional[str] = None

class ContentInput(BaseModel):
    language_code: str
    language_name: str
    logo_url: Optional[str] = None
    content: List[ContentItem]

def split_sentences(text):
    if not text or not text.strip():
        return []
    sentences = re.split(r'(?<=[.!?।])\s+', text.strip())
    # Filter out empty strings and ensure we have at least one sentence
    sentences = [s.strip() for s in sentences if s.strip()]
    if not sentences and text.strip():
        # If no sentence delimiters found, return the whole text as one sentence
        sentences = [text.strip()]
    return sentences

def remove_white_background(image):
    """Remove white background from logo and make it transparent"""
    image = image.convert("RGBA")
    data = image.getdata()
    
    new_data = []
    for item in data:
        # Change all white (also shades of whites) pixels to transparent
        # You can adjust the threshold (240) to be more or less aggressive
        if item[0] > 240 and item[1] > 240 and item[2] > 240:
            new_data.append((255, 255, 255, 0))  # Transparent
        else:
            new_data.append(item)
    
    image.putdata(new_data)
    return image

def create_logo_overlay(logo_path, clips_dir, idx, i):
    """Create a separate logo overlay image"""
    if not logo_path or not os.path.exists(logo_path):
        return None
    
    try:
        total_height = HEIGHT + LOGO_HEIGHT
        img = Image.new("RGBA", (WIDTH, total_height), (0, 0, 0, 0))
        
        logo = Image.open(logo_path).convert("RGBA")
        # Remove white background
        logo = remove_white_background(logo)
        
        # Resize logo to be larger and more prominent
        max_logo_width = 180  # Increased width
        max_logo_height = LOGO_HEIGHT - 20  # Leave some padding
        logo.thumbnail((max_logo_width, max_logo_height), Image.LANCZOS)
        
        # Position logo at top right above the frame
        logo_x = WIDTH - logo.width - 20  # 20px margin from right edge
        logo_y = 10  # 10px from top
        
        img.paste(logo, (logo_x, logo_y), logo)  # Paste logo with alpha
        
        path = os.path.join(clips_dir, f"logo_overlay_{idx}_{i}.png")
        img.save(path)
        print(f"✅ Logo overlay created at ({logo_x}, {logo_y})")
        return path
    except Exception as e:
        print(f"❌ Logo overlay error: {e}")
        return None

def get_audio_duration(path):
    return float(mediainfo(path)['duration'])

def get_video_duration(path):
    """Get duration of a video file"""
    try:
        info = mediainfo(path)
        return float(info.get('duration', 0))
    except:
        return 0

def auto_crop_image(image_path, output_path):
    img = Image.open(image_path).convert("RGB")
    target_w, target_h = 720, 1280
    scale = max(target_w / img.width, target_h / img.height)
    img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    x = (img.width - target_w) // 2
    y = (img.height - target_h) // 2
    cropped = img.crop((x, y, x + target_w, y + target_h))
    cropped.save(output_path, "PNG", quality=95)

def process_video_segment(seg, clips_dir, lang_info, idx):
    """Process a single video segment with all its sentences.

    Returns (final_clips, subtitle_entries, segment_duration):
      - subtitle_entries: list of (text, duration) in playback order, in the
        same language/script as the spoken audio
      - segment_duration: total playback time of this segment (including any
        trailing silence), so the caller can keep a global subtitle timeline
        in sync across segments
    """
    sentences = split_sentences(seg["text"])
    
    # Handle empty text case
    if not sentences:
        print(f"⚠️ No sentences found for segment {idx}, skipping...")
        return [], [], 0
    
    video_duration = get_video_duration(seg["path"]) if seg["type"] == "video" else 0
    print(f"📊 Segment {idx}: Type={seg['type']}, Video duration={video_duration}s, Sentences={len(sentences)}")
    
    # Calculate total audio duration for all sentences
    total_audio_duration = 0
    audio_files = []
    subtitle_files = []
    logo_overlay_files = []
    
    # Generate all audio and subtitles first
    for i, sentence in enumerate(sentences):
        audio_path = os.path.join(clips_dir, f"audio_{idx}_{i}.mp3")
        engine_used = tts_synthesize(sentence, audio_path, lang_info)
        print(f"  🔊 Sentence {i} synthesized via {engine_used} TTS")
        audio_duration = get_audio_duration(audio_path)
        total_audio_duration += audio_duration
        audio_files.append((audio_path, audio_duration))
        
        subtitle_path = create_subtitle_image(sentence, idx, i, clips_dir, font_path=lang_info.font_path)
        subtitle_files.append(subtitle_path)
        
        # Create separate logo overlay
        logo_overlay_path = create_logo_overlay(seg.get("logo_path"), clips_dir, idx, i)
        logo_overlay_files.append(logo_overlay_path)
        
        print(f"  Sentence {i}: Duration={audio_duration:.2f}s, Text={sentence[:30]}...")
    
    print(f"📊 Total audio duration: {total_audio_duration:.2f}s")

    # Subtitle text/timing entries in playback order, same language/script as audio
    subtitle_entries = [(sentences[i], audio_files[i][1]) for i in range(len(sentences))]
    
    final_clips = []
    
    if seg["type"] == "video":
        # Check if we need to loop the video or let it play silently
        if total_audio_duration > video_duration:
            # Video is shorter than audio - need to loop
            print(f"📹 Video duration ({video_duration}s) < Audio duration ({total_audio_duration}s) - Will loop video")
            
            # Concatenate all audio files into one
            combined_audio = os.path.join(clips_dir, f"combined_audio_{idx}.mp3")
            if len(audio_files) > 1:
                concat_audio_cmd = ["ffmpeg"]
                for audio_path, _ in audio_files:
                    concat_audio_cmd += ["-i", audio_path]
                concat_audio_cmd += ["-filter_complex", f"concat=n={len(audio_files)}:v=0:a=1", "-y", combined_audio]
                subprocess.run(concat_audio_cmd, check=True)
            else:
                shutil.copy(audio_files[0][0], combined_audio)
            
            # Create a single clip with looped video for entire audio duration
            out_clip = os.path.join(clips_dir, f"clip_{idx}_complete.mp4")
            
            # Build subtitle and logo switching filters
            subtitle_video, logo_video = create_dynamic_overlays(subtitle_files, logo_overlay_files, audio_files, clips_dir)
            
            cmd = create_ffmpeg_command_with_dynamic_overlays(
                seg["path"],
                subtitle_video,
                logo_video,
                combined_audio,
                seg.get("overlay"),
                out_clip,
                duration=total_audio_duration,
                is_video=True,
                loop_video=True
            )
            
            print(f"🎬 Running FFmpeg command for looped video...")
            subprocess.run(cmd, check=True)
            final_clips.append(out_clip)
            segment_duration = total_audio_duration
        
        else:
            # Video is longer than or equal to audio
            print(f"📹 Video duration ({video_duration}s) >= Audio duration ({total_audio_duration}s) - Will play full video")
            
            # Create a single clip for the entire video duration
            out_clip = os.path.join(clips_dir, f"clip_{idx}_complete.mp4")
            
            # Concatenate all audio files and add silence for remaining duration
            combined_audio = os.path.join(clips_dir, f"combined_audio_{idx}.mp3")
            
            if len(audio_files) > 1:
                concat_audio_cmd = ["ffmpeg"]
                for audio_path, _ in audio_files:
                    concat_audio_cmd += ["-i", audio_path]
                concat_audio_cmd += ["-filter_complex", f"concat=n={len(audio_files)}:v=0:a=1", "-y", combined_audio]
                subprocess.run(concat_audio_cmd, check=True)
            else:
                shutil.copy(audio_files[0][0], combined_audio)
            
            # Add silence to match video duration
            remaining_duration = video_duration - total_audio_duration
            if remaining_duration > 0:
                print(f"📹 Adding {remaining_duration:.2f}s of silence to audio")
                final_audio = os.path.join(clips_dir, f"final_audio_{idx}.mp3")
                subprocess.run([
                    "ffmpeg", "-i", combined_audio,
                    "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={remaining_duration}",
                    "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1",
                    "-y", final_audio
                ], check=True)
                combined_audio = final_audio
            
            # Create dynamic overlays that disappear after text ends
            subtitle_video, logo_video = create_dynamic_overlays_with_silence(
                subtitle_files, logo_overlay_files, audio_files, total_audio_duration, video_duration, clips_dir
            )
            
            cmd = create_ffmpeg_command_with_dynamic_overlays(
                seg["path"],
                subtitle_video,
                logo_video,
                combined_audio,
                seg.get("overlay"),
                out_clip,
                duration=video_duration,
                is_video=True,
                loop_video=False
            )
            
            print(f"🎬 Running FFmpeg command for full video with silence...")
            subprocess.run(cmd, check=True)
            final_clips.append(out_clip)
            segment_duration = video_duration
    
    else:
        # Image processing - keep as individual clips for each sentence
        print(f"🖼️ Processing image segment with {len(sentences)} sentences")
        for i, (audio_info, subtitle_path, logo_overlay_path) in enumerate(zip(audio_files, subtitle_files, logo_overlay_files)):
            audio_path, audio_duration = audio_info
            out_clip = os.path.join(clips_dir, f"clip_{idx}_{i}.mp4")
            
            cmd = create_ffmpeg_command_with_separate_overlays(
                seg["path"],
                subtitle_path,
                logo_overlay_path,
                audio_path,
                seg.get("overlay"),
                out_clip,
                duration=audio_duration,
                is_video=False
            )
            
            subprocess.run(cmd, check=True)
            final_clips.append(out_clip)
        segment_duration = total_audio_duration
    
    return final_clips, subtitle_entries, segment_duration

def create_dynamic_overlays(subtitle_files, logo_overlay_files, audio_files, clips_dir):
    """Create videos with subtitles and logos that change based on timing"""
    # Create subtitle video
    subtitle_video = os.path.join(clips_dir, "subtitle_video.mp4")
    concat_cmd = ["ffmpeg"]
    
    for i, ((_, duration), subtitle_path) in enumerate(zip(audio_files, subtitle_files)):
        concat_cmd += ["-loop", "1", "-t", str(duration), "-i", subtitle_path]
    
    filter_complex = ""
    for i in range(len(subtitle_files)):
        filter_complex += f"[{i}:v]scale=720:{HEIGHT + LOGO_HEIGHT},fps=25,format=rgba,setsar=1[v{i}];"
    
    filter_complex += "".join([f"[v{i}]" for i in range(len(subtitle_files))])
    filter_complex += f"concat=n={len(subtitle_files)}:v=1:a=0[outv]"
    
    concat_cmd += [
        "-filter_complex", filter_complex, 
        "-map", "[outv]", 
        "-c:v", "png",
        "-pix_fmt", "rgba",
        "-y", subtitle_video
    ]
    subprocess.run(concat_cmd, check=True)
    
    # Create logo video
    logo_video = None
    valid_logos = [logo for logo in logo_overlay_files if logo is not None]
    if valid_logos:
        logo_video = os.path.join(clips_dir, "logo_video.mp4")
        concat_cmd = ["ffmpeg"]
        
        for i, ((_, duration), logo_path) in enumerate(zip(audio_files, logo_overlay_files)):
            if logo_path:
                concat_cmd += ["-loop", "1", "-t", str(duration), "-i", logo_path]
            else:
                # Create empty frame for missing logos
                empty_logo = os.path.join(clips_dir, f"empty_logo_{i}.png")
                empty_img = Image.new("RGBA", (WIDTH, HEIGHT + LOGO_HEIGHT), (0, 0, 0, 0))
                empty_img.save(empty_logo)
                concat_cmd += ["-loop", "1", "-t", str(duration), "-i", empty_logo]
        
        filter_complex = ""
        for i in range(len(audio_files)):
            filter_complex += f"[{i}:v]scale=720:{HEIGHT + LOGO_HEIGHT},fps=25,format=rgba,setsar=1[v{i}];"
        
        filter_complex += "".join([f"[v{i}]" for i in range(len(audio_files))])
        filter_complex += f"concat=n={len(audio_files)}:v=1:a=0[outv]"
        
        concat_cmd += [
            "-filter_complex", filter_complex, 
            "-map", "[outv]", 
            "-c:v", "png",
            "-pix_fmt", "rgba",
            "-y", logo_video
        ]
        subprocess.run(concat_cmd, check=True)
    
    return subtitle_video, logo_video

def create_dynamic_overlays_with_silence(subtitle_files, logo_overlay_files, audio_files, total_audio_duration, video_duration, clips_dir):
    """Create videos with overlays that disappear after audio ends"""
    # Create subtitle video with silence
    subtitle_video = os.path.join(clips_dir, "subtitle_video.mp4")
    concat_cmd = ["ffmpeg"]
    
    # Add all subtitle images with their durations
    for i, ((_, duration), subtitle_path) in enumerate(zip(audio_files, subtitle_files)):
        concat_cmd += ["-loop", "1", "-t", str(duration), "-i", subtitle_path]
    
    # Add empty subtitle for silent part
    if video_duration > total_audio_duration:
        empty_subtitle = create_subtitle_image("", 999, 999, clips_dir)
        silent_duration = video_duration - total_audio_duration
        concat_cmd += ["-loop", "1", "-t", str(silent_duration), "-i", empty_subtitle]
        total_inputs = len(subtitle_files) + 1
    else:
        total_inputs = len(subtitle_files)
    
    filter_complex = ""
    for i in range(total_inputs):
        filter_complex += f"[{i}:v]scale=720:{HEIGHT + LOGO_HEIGHT},fps=25,format=rgba,setsar=1[v{i}];"
    
    filter_complex += "".join([f"[v{i}]" for i in range(total_inputs)])
    filter_complex += f"concat=n={total_inputs}:v=1:a=0[outv]"
    
    concat_cmd += [
        "-filter_complex", filter_complex, 
        "-map", "[outv]", 
        "-c:v", "png",
        "-pix_fmt", "rgba",
        "-y", subtitle_video
    ]
    subprocess.run(concat_cmd, check=True)
    
    # Create logo video with silence
    logo_video = None
    valid_logos = [logo for logo in logo_overlay_files if logo is not None]
    if valid_logos:
        logo_video = os.path.join(clips_dir, "logo_video.mp4")
        concat_cmd = ["ffmpeg"]
        
        # Add all logo images with their durations
        for i, ((_, duration), logo_path) in enumerate(zip(audio_files, logo_overlay_files)):
            if logo_path:
                concat_cmd += ["-loop", "1", "-t", str(duration), "-i", logo_path]
            else:
                # Create empty frame for missing logos
                empty_logo = os.path.join(clips_dir, f"empty_logo_{i}.png")
                empty_img = Image.new("RGBA", (WIDTH, HEIGHT + LOGO_HEIGHT), (0, 0, 0, 0))
                empty_img.save(empty_logo)
                concat_cmd += ["-loop", "1", "-t", str(duration), "-i", empty_logo]
        
        # Add empty logo for silent part
        if video_duration > total_audio_duration:
            empty_logo_silent = os.path.join(clips_dir, "empty_logo_silent.png")
            empty_img = Image.new("RGBA", (WIDTH, HEIGHT + LOGO_HEIGHT), (0, 0, 0, 0))
            empty_img.save(empty_logo_silent)
            silent_duration = video_duration - total_audio_duration
            concat_cmd += ["-loop", "1", "-t", str(silent_duration), "-i", empty_logo_silent]
            total_logo_inputs = len(audio_files) + 1
        else:
            total_logo_inputs = len(audio_files)
        
        filter_complex = ""
        for i in range(total_logo_inputs):
            filter_complex += f"[{i}:v]scale=720:{HEIGHT + LOGO_HEIGHT},fps=25,format=rgba,setsar=1[v{i}];"
        
        filter_complex += "".join([f"[v{i}]" for i in range(total_logo_inputs)])
        filter_complex += f"concat=n={total_logo_inputs}:v=1:a=0[outv]"
        
        concat_cmd += [
            "-filter_complex", filter_complex, 
            "-map", "[outv]", 
            "-c:v", "png",
            "-pix_fmt", "rgba",
            "-y", logo_video
        ]
        subprocess.run(concat_cmd, check=True)
    
    return subtitle_video, logo_video

def create_ffmpeg_command_with_dynamic_overlays(media_path, subtitle_video_path, logo_video_path, audio_path, overlay_path, 
                                               output_path, duration, is_video, loop_video=False):
    """Create FFmpeg command with pre-made subtitle and logo videos"""
    cmd = ["ffmpeg"]
    
    if is_video:
        if loop_video:
            cmd += ["-stream_loop", "-1", "-t", str(duration), "-i", media_path]
        else:
            cmd += ["-i", media_path]
    else:
        cmd += ["-loop", "1", "-t", str(duration), "-i", media_path]
    
    cmd += ["-i", subtitle_video_path, "-i", audio_path]
    input_idx = 3
    
    if logo_video_path:
        cmd += ["-i", logo_video_path]
        logo_input_idx = input_idx
        input_idx += 1
    else:
        logo_input_idx = None
    
    if overlay_path and os.path.exists(overlay_path):
        cmd += ["-i", overlay_path]
        overlay_input_idx = input_idx
    else:
        overlay_input_idx = None
    
    # Build filter chain - main video in bottom part, then overlay, then subtitles, then logo on top
    if is_video:
        # Scale main video and pad it to create space for logo at top
        fc = f"[0:v]scale=720:{HEIGHT}:force_original_aspect_ratio=increase,crop=720:{HEIGHT},setsar=1,fps=25[bg];"
        fc += f"[bg]pad=720:{HEIGHT + LOGO_HEIGHT}:0:{LOGO_HEIGHT}:black[bg_with_space];"
    else:
        # For images, scale and pad
        fc = f"[0:v]scale=720:{HEIGHT},fps=25[bg];"
        fc += f"[bg]pad=720:{HEIGHT + LOGO_HEIGHT}:0:{LOGO_HEIGHT}:black[bg_with_space];"
    
    # Apply overlay first (if exists)
    if overlay_input_idx is not None:
        fc += f"[{overlay_input_idx}:v]scale=720:{HEIGHT + LOGO_HEIGHT},format=rgba[ovl];"
        fc += "[bg_with_space][ovl]overlay=0:0:format=auto[tmp1];"
    else:
        fc += "[bg_with_space]copy[tmp1];"
    
    # Apply subtitles
    fc += f"[1:v]scale=720:{HEIGHT + LOGO_HEIGHT},format=rgba[sub];"
    fc += "[tmp1][sub]overlay=0:0:format=auto[tmp2];"
    
    # Apply logo on top (if exists)
    if logo_input_idx is not None:
        fc += f"[{logo_input_idx}:v]scale=720:{HEIGHT + LOGO_HEIGHT},format=rgba[logo];"
        fc += f"[tmp2][logo]overlay=0:0:format=auto[v]"
    else:
        fc += "[tmp2]copy[v]"
    
    cmd += [
        "-filter_complex", fc,
        "-map", "[v]", "-map", "2:a",
        "-t", str(duration),
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k",
        "-pix_fmt", "yuv420p",
        "-y", output_path
    ]
    
    return cmd

def create_ffmpeg_command_with_separate_overlays(media_path, subtitle_path, logo_overlay_path, audio_path, overlay_path, 
                                                output_path, duration, is_video, loop_video=False, video_start_time=0):
    """Create FFmpeg command with separate subtitle and logo overlays"""
    cmd = ["ffmpeg"]
    
    if is_video:
        if loop_video:
            cmd += ["-stream_loop", "-1", "-t", str(duration), "-i", media_path]
        else:
            cmd += ["-ss", str(video_start_time), "-t", str(duration), "-i", media_path]
    else:
        cmd += ["-loop", "1", "-t", str(duration), "-i", media_path]
    
    cmd += ["-i", subtitle_path, "-i", audio_path]
    input_idx = 3
    
    if logo_overlay_path:
        cmd += ["-i", logo_overlay_path]
        logo_input_idx = input_idx
        input_idx += 1
    else:
        logo_input_idx = None
    
    if overlay_path:
        cmd += ["-i", overlay_path]
        overlay_input_idx = input_idx
    else:
        overlay_input_idx = None
    
    # Build filter chain with logo above overlay
    if is_video:
        fc = f"[0:v]scale=720:{HEIGHT},fps=25,format=rgba[bg];"
        fc += f"[bg]pad=720:{HEIGHT + LOGO_HEIGHT}:0:{LOGO_HEIGHT}:black[bg_with_space];"
    else:
        fc = f"[0:v]scale=720:{HEIGHT},fps=25,format=rgba[bg];"
        fc += f"[bg]pad=720:{HEIGHT + LOGO_HEIGHT}:0:{LOGO_HEIGHT}:black[bg_with_space];"
    
    # Apply overlay first (if exists)
    if overlay_input_idx is not None:
        fc += f"[{overlay_input_idx}:v]scale=720:{HEIGHT + LOGO_HEIGHT},format=rgba[ovl];"
        fc += "[bg_with_space][ovl]overlay=0:0[tmp1];"
    else:
        fc += "[bg_with_space]copy[tmp1];"
    
    # Apply subtitles
    fc += "[tmp1][1:v]overlay=0:0[tmp2];"
    
    # Apply logo on top (if exists)
    if logo_input_idx is not None:
        fc += f"[tmp2][{logo_input_idx}:v]overlay=0:0[v]"
    else:
        fc += "[tmp2]copy[v]"
    
    cmd += [
        "-filter_complex", fc,
        "-map", "[v]", "-map", "2:a",
        "-c:v", "libx264", "-c:a", "aac",
        "-shortest", "-y", output_path
    ]
    
    return cmd

@app.post("/generate-video")
def generate_video(data: ContentInput):
    request_id = uuid4().hex
    CLIPS = os.path.join(OUTPUT, request_id)
    os.makedirs(CLIPS, exist_ok=True)

    try:
        # Process logo_url
        logo_path = None
        if data.logo_url:
            try:
                logo_ext = os.path.splitext(data.logo_url)[-1] or ".png"
                logo_path = os.path.join(CLIPS, f"logo_{uuid4().hex}{logo_ext}")
                response = requests.get(data.logo_url, timeout=10)
                response.raise_for_status()
                with open(logo_path, "wb") as f:
                    f.write(response.content)
                
                # Process logo to remove white background and maintain transparency
                logo_img = Image.open(logo_path).convert("RGBA")
                logo_img = remove_white_background(logo_img)
                # Resize logo to be larger and more prominent  
                max_logo_width = 200  # Increased size
                max_logo_height = LOGO_HEIGHT - 20  # Leave padding
                logo_img.thumbnail((max_logo_width, max_logo_height), Image.LANCZOS)
                logo_img.save(logo_path)
                print(f"✅ Logo downloaded and processed: {logo_path}")
            except Exception as e:
                print(f"⚠️ Failed to process logo, continuing without it: {str(e)}")
                logo_path = None

        segments = []
        for item in data.content:
            ext = ".mp4" if item.type == "video" else ".png"
            media_path = os.path.join(CLIPS, f"media_{uuid4().hex}{ext}")
            
            if item.type == "video":
                with open(media_path, "wb") as f:
                    f.write(requests.get(item.url).content)
            else:
                raw_path = os.path.join(CLIPS, f"raw_{uuid4().hex}.png")
                with open(raw_path, "wb") as f:
                    f.write(requests.get(item.url).content)
                auto_crop_image(raw_path, media_path)

            overlay_path = None
            if item.overlay_url:
                overlay_ext = os.path.splitext(item.overlay_url)[-1]
                overlay_path = os.path.join(CLIPS, f"overlay_{uuid4().hex}{overlay_ext}")
                with open(overlay_path, "wb") as f:
                    f.write(requests.get(item.overlay_url).content)
                # Resize overlay to match new dimensions
                overlay_img = Image.open(overlay_path).convert("RGBA").resize((720, HEIGHT + LOGO_HEIGHT))
                overlay_img.save(overlay_path)

            segments.append({
                "type": item.type,
                "path": media_path,
                "text": item.text,
                "overlay": overlay_path,
                "logo_path": logo_path
            })

        # Detect language once for the whole request (language_code, then
        # text, is used to pick TTS voices + subtitle font consistently
        # across every segment).
        combined_text = " ".join(item.text for item in data.content if item.text)
        lang_info = detect_language(data.language_code, data.language_name, combined_text)
        print(f"🌐 Detected language: {lang_info.display_name} ({lang_info.bcp47_code})")

        # Process all segments, keeping a running global subtitle timeline
        final_clips = []
        global_subtitle_entries = []  # (start_seconds, end_seconds, text)
        cursor = 0.0
        for idx, seg in enumerate(segments):
            clips, subtitle_entries, segment_duration = process_video_segment(seg, CLIPS, lang_info, idx)
            final_clips.extend(clips)

            running = cursor
            for text, dur in subtitle_entries:
                global_subtitle_entries.append((running, running + dur, text))
                running += dur
            cursor += segment_duration

        # Concatenate all clips
        final_path = os.path.join(OUTPUT, f"{request_id}.mp4")
        concat_list = os.path.join(CLIPS, "concat.txt")
        with open(concat_list, "w") as f:
            for clip in final_clips:
                f.write(f"file '{os.path.abspath(clip)}'\n")

        subprocess.run([
            "ffmpeg", "-f", "concat", "-safe", "0", "-i", concat_list,
            "-c", "copy", "-y", final_path
        ], check=True)

        # Generate thumbnail
        thumbnail_path = os.path.join("uploads/thumbnail", f"{request_id}.jpg")
        os.makedirs(os.path.dirname(thumbnail_path), exist_ok=True)
        subprocess.run([
            "ffmpeg", "-i", final_path, "-ss", "00:00:01.000",
            "-vframes", "1", "-q:v", "2", "-y", thumbnail_path
        ], check=True)

        # Generate timed subtitle files (SRT + WebVTT), in the same
        # language/script as the spoken audio.
        subtitle_dir = "uploads/subtitles"
        os.makedirs(subtitle_dir, exist_ok=True)
        srt_path = os.path.join(subtitle_dir, f"{request_id}.srt")
        vtt_path = os.path.join(subtitle_dir, f"{request_id}.vtt")
        write_srt(global_subtitle_entries, srt_path)
        write_vtt(global_subtitle_entries, vtt_path)

        shutil.rmtree(CLIPS, ignore_errors=True)

        return JSONResponse({
            "message": "✅ Video created successfully",
            "video_path": os.path.basename(final_path),
            "thumbnail_path": os.path.basename(thumbnail_path),
            "subtitle_srt_path": os.path.basename(srt_path),
            "subtitle_vtt_path": os.path.basename(vtt_path),
            "language": lang_info.bcp47_code
        })

    except Exception as e:
        shutil.rmtree(CLIPS, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"❌ Error: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main_api_working:app", host="0.0.0.0", port=8000, reload=True)