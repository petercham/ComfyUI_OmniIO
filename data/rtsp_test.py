# rtsp_test.py (移除 -t 参数版)
import sys
import json
import av
import subprocess
import socket
import time
import os
import threading
import psutil # pip install psutil

def find_free_port():
    """查找可用端口"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        s.listen(1)
        port = s.getsockname()[1]
    return port

def test_push_pull_flow(encoder_name, encoder_type, encoder_details=None):
    """
    使用 FFmpeg 推流 + PyAV 拉流来验证编码器的 RTSP 兼容性。
    FFmpeg 使用 -listen 1 作为服务器。
    Returns: (status: str, reason: str)
    Status: 'push_failed', 'pull_failed', 'pull_success'
    """
    port = find_free_port()
    rtsp_url = f"rtsp://127.0.0.1:{port}/test_stream"
    
    # 1. Prepare FFmpeg push command (as a server)
    input_args = []
    push_cmd_base = [
        "ffmpeg", "-loglevel", "quiet", # Reduce noise
        "-nostats"
    ]
    if encoder_type == "video":
        # Use a common resolution/frame rate for better compatibility
        # [FIX] Remove -t 5 to allow continuous streaming
        input_args = ["-f", "lavfi", "-i", "testsrc=size=320x240:rate=30"] # Removed -t 5
    elif encoder_type == "audio":
        # Use a common sample rate for better compatibility
        # [FIX] Remove -t 5 to allow continuous streaming
        input_args = ["-f", "lavfi", "-i", "anoisesrc=r=44100"] # Removed -t 5
    elif encoder_type == "subtitle":
        # Subtitles are complex, skip for now
        return "push_failed", "Subtitles not supported for push/pull test"
    else:
        return "push_failed", f"Unsupported encoder type: {encoder_type}"

    # Add encoder-specific options for better compatibility
    video_encoder_opt = encoder_name if encoder_type == "video" else "libx264"
    audio_encoder_opt = encoder_name if encoder_type == "audio" else "aac"
    
    # Hardware-specific options
    if "nvenc" in encoder_name:
        video_encoder_opt = encoder_name
        encoder_options = ["-preset", "p1", "-tune", "ll"] # NVIDIA low latency
    elif "qsv" in encoder_name:
        video_encoder_opt = encoder_name
        encoder_options = ["-preset", "veryfast"] # Intel QSV
    elif "amf" in encoder_name:
        video_encoder_opt = encoder_name
        encoder_options = ["-usage", "transcoding"] # AMD AMF
    elif "mf" in encoder_name:
        # Media Foundation encoders might benefit from specific settings
        video_encoder_opt = encoder_name
        encoder_options = ["-profile:v", "baseline", "-level", "4.0"] # Example for H.264_MF
    else:
        # Software encoders
        encoder_options = []
    
    push_cmd = push_cmd_base + input_args + [
        "-c:v", video_encoder_opt,
        "-c:a", audio_encoder_opt,
    ] + encoder_options + [
        "-listen", "1",           # Key: FFmpeg as RTSP server
        "-timeout", "5000000",    # Server timeout (microseconds)
        "-f", "rtsp",
        rtsp_url
    ]

    push_process = None
    pull_success = False
    pull_error = ""
    
    # Threading event for pulling timeout
    pull_done_event = threading.Event()
    
    try:
        # 2. Start FFmpeg push (as server)
        print(f"    [PUSH] Starting FFmpeg RTSP server for {encoder_type} encoder '{encoder_name}' on port {port}...")
        push_process = subprocess.Popen(push_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        
        # 3. [NEW] Wait for FFmpeg server to start listening using psutil
        print(f"    [PUSH] Waiting for FFmpeg server to listen on port {port}...")
        server_started = False
        # [FIX] Shorter sleep, more iterations
        for i in range(30):  # 30次 * 0.2秒 = 6秒总等待时间
            time.sleep(0.2) # Shorter interval
            
            # [FIX] Check poll first to catch early exits
            # ... 在 test_push_pull_flow 函数的 try...except 块中 ...
            if push_process.poll() is not None:
                # Process has exited, read its stdout and stderr
                stdout_data, stderr_data = push_process.communicate()
                # Decode both outputs
                stdout_decoded = stdout_data.decode('utf-8', errors='ignore').strip()
                stderr_decoded = stderr_data.decode('utf-8', errors='ignore').strip()
                # Combine them for searching
                combined_output = stdout_decoded + "\n" + stderr_decoded
                # Extract key error lines
                error_lines = [line for line in combined_output.split('\n') if any(keyword in line.lower() for keyword in ['error', 'unsupported', 'invalid', 'failed', 'exit'])]
                concise_error = ' | '.join(error_lines[-3:]) if error_lines else combined_output[:200] # Take last 3 key errors or first 200 chars
                print(f"    [PUSH] FFmpeg process for {encoder_name} exited quickly. Combined Output: {concise_error}")
                return "push_failed", f"FFmpeg startup failed: {concise_error}"
            
            try:
                # 检查是否有进程在监听我们指定的端口
                conns = psutil.net_connections(kind='inet')
                for conn in conns:
                    if conn.status == 'LISTEN' and conn.laddr.port == port:
                        server_started = True
                        print(f"    [PUSH] RTSP server confirmed listening on port {port}.")
                        break
                if server_started:
                    break
            except Exception as e:
                print(f"    [PUSH-DEBUG] Error checking port with psutil (attempt {i+1}): {e}")
                # If psutil fails, continue loop, hope process starts/stops soon
                continue # Continue to next iteration even if psutil fails

        if not server_started:
            # [FIX] Check if process died during the longer loop
            # ... 在 test_push_pull_flow 函数的 try...except 块中 ...
            if push_process.poll() is not None:
                # Process has exited, read its stdout and stderr
                stdout_data, stderr_data = push_process.communicate()
                # Decode both outputs
                stdout_decoded = stdout_data.decode('utf-8', errors='ignore').strip()
                stderr_decoded = stderr_data.decode('utf-8', errors='ignore').strip()
                # Combine them for searching
                combined_output = stdout_decoded + "\n" + stderr_decoded
                # Extract key error lines
                error_lines = [line for line in combined_output.split('\n') if any(keyword in line.lower() for keyword in ['error', 'unsupported', 'invalid', 'failed', 'exit'])]
                concise_error = ' | '.join(error_lines[-3:]) if error_lines else combined_output[:200] # Take last 3 key errors or first 200 chars
                print(f"    [PUSH] FFmpeg process for {encoder_name} exited quickly. Combined Output: {concise_error}")
                return "push_failed", f"FFmpeg startup failed: {concise_error}"
            else:
                print(f"    [PUSH] FFmpeg process alive but no RTSP server detected after {30 * 0.2} seconds for {encoder_name}.")
                # [FIX] Kill the process if it seems stuck
                push_process.terminate()
                try:
                    push_process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    push_process.kill()
                    push_process.wait(timeout=1)
                return "push_failed", "FFmpeg process alive but RTSP server not detected (possible encoder hang/unsupported format)"

        # 4. Start PyAV pull in a separate thread
        pull_success = False
        pull_error = ""
        pyav_container = None # Initialize container variable
        
        def pull_worker():
            nonlocal pull_success, pull_error, pyav_container
            try:
                print(f"    [PULL] Attempting PyAV pull from {rtsp_url}...")
                # Optimize PyAV connection options
                options={'rtsp_transport': 'tcp', 'timeout': '10000000'} # Use TCP transport, 10s timeout
                pyav_container = av.open(rtsp_url, mode='r', format='rtsp', options=options)
                
                # Try to read frames for a maximum of 5 seconds
                start_time = time.time()
                frame_count = 0
                while time.time() - start_time < 5.0: # Pull for max 5 seconds
                    try:
                        packet = next(pyav_container.demux())
                        for frame in packet.decode():
                            frame_count += 1
                            if frame_count >= 2: # Target at least 2 frames
                                pull_success = True
                                print(f"    [PULL] Successfully pulled {frame_count} frames for {encoder_name} within time limit.")
                                pull_done_event.set() # Signal main thread
                                return
                    except StopIteration:
                        # End of stream reached
                        print(f"    [PULL] End of stream reached for {encoder_name} after {frame_count} frames.")
                        pull_success = True
                        pull_done_event.set()
                        return
                    # Handle PyAV errors during demux/decode
                    except Exception as demux_err:
                        # Check if it's a PyAV-specific error (inherits from OSError)
                        if isinstance(demux_err, OSError):
                            pull_error = f"PyAV demux/decode error: {demux_err}"
                        else:
                            pull_error = f"Unexpected demux/decode error: {demux_err}"
                        pull_done_event.set() # Signal main thread
                        return
                    if pull_done_event.is_set(): # Check if main thread signaled timeout
                        print(f"    [PULL] Pull worker interrupted by main thread timeout.")
                        return
                        
                # If loop exits without meeting frame count goal
                if not pull_success:
                    pull_error = f"Timed out after 5 seconds, pulled only {frame_count} frames"
                    pull_done_event.set() # Signal main thread
                    
            # Handle PyAV errors during open/connect
            except Exception as open_err:
                # Check if it's a PyAV-specific error (inherits from OSError)
                if isinstance(open_err, OSError):
                    pull_error = f"PyAV open/connect error: {open_err}"
                else:
                    pull_error = f"Python error during open: {open_err}"
                pull_done_event.set() # Signal main thread
        
        pull_thread = threading.Thread(target=pull_worker)
        pull_thread.daemon = True
        pull_thread.start()
        
        # Wait for pull thread to finish or timeout
        pull_thread.join(timeout=12) # Overall timeout for pull operation (10s + buffer)

        if pull_thread.is_alive():
            pull_error = "Pull operation timed out (PyAV may not support this RTSP stream or server, or stream was too slow)"
            print(f"    [PULL] Pull timed out for {encoder_name}: {pull_error}")
            pull_done_event.set() # Ensure worker stops
            # Try to close container if it was opened
            if pyav_container:
                try:
                    pyav_container.close()
                    print(f"    [PULL] Closed PyAV container due to timeout for {encoder_name}.")
                except Exception as e:
                    print(f"    [PULL] Error closing PyAV container after timeout: {e}")
            return "pull_failed", pull_error

        # Wait a tiny bit more to ensure event is processed if worker finished normally
        time.sleep(0.1)
        # Check if pull_done_event was set by the worker thread (either success or failure)
        if not pull_done_event.is_set():
             # This shouldn't happen if join() worked, but just in case
             pull_error = "Pull thread finished without setting event"
             return "pull_failed", pull_error


    except Exception as e:
        print(f"    [PUSH] Exception during push setup for {encoder_name}: {e}")
        return "push_failed", f"Push setup error: {e}"
    finally:
        # 5. Clean up FFmpeg process
        if push_process and push_process.poll() is None:
            push_process.terminate()
            try:
                push_process.wait(timeout=3) # Increased timeout for FFmpeg cleanup
            except subprocess.TimeoutExpired:
                push_process.kill()
                push_process.wait(timeout=1)

    # 6. Determine final status based on pull result
    if not pull_success:
        print(f"    [PULL] Pull failed for {encoder_name}: {pull_error}")
        # If push was started successfully (process didn't exit early with error), but pull failed
        # We assume push worked, but pull failed
        return "pull_failed", pull_error
    else:
        print(f"    [PULL] Pull successful for {encoder_name}.")
        return "pull_success", "Push and Pull successful"

def main():
    # 1. Load all encoders from av_codec_cleaned_encoders.json
    script_dir = os.path.dirname(os.path.abspath(__file__)) # 获取脚本所在目录
    encoder_file = os.path.join(script_dir, "av_codec_cleaned_encoders.json") # 拼接完整路径

    # 重要：明确指定 encoding='utf-8'
    with open(encoder_file, 'r', encoding='utf-8') as f: 
        encoder_data = json.load(f)

    # Separate encoders by type
    video_encoders = []
    audio_encoders = []
    subtitle_encoders = []
    for name, details in encoder_data.items():
        if name == "_meta_data": # Skip metadata
            continue
        if isinstance(details, dict) and details.get("is_encoder"): # Check if it's an encoder
             enc_type = details.get("type", "unknown").lower()
             if enc_type == "video":
                 video_encoders.append(name)
             elif enc_type == "audio":
                 audio_encoders.append(name)
             elif enc_type == "subtitle":
                 subtitle_encoders.append(name)

    print(f"Found {len(video_encoders)} video encoders.")
    print(f"Found {len(audio_encoders)} audio encoders.")
    print(f"Found {len(subtitle_encoders)} subtitle encoders.")

    # Use dictionaries to store results and reasons with three-tier status
    rtsp_results = {
        "video": {
            "push_failed": {}, # {name: reason}
            "pull_failed": {}, # {name: reason}
            "pull_success": {} # {name: reason}
        },
        "audio": {
            "push_failed": {},
            "pull_failed": {},
            "pull_success": {}
        },
        "subtitle": {
            "push_failed": {},
            "pull_failed": {},
            "pull_success": {}
        }
    }

    # 2. Test each encoder
    print("\n--- Testing Video Encoders ---")
    for enc_name in video_encoders:
        encoder_details = encoder_data.get(enc_name, {})
        status, reason = test_push_pull_flow(enc_name, "video", encoder_details)
        rtsp_results["video"][f"{status}"][enc_name] = reason

    print("\n--- Testing Audio Encoders ---")
    for enc_name in audio_encoders:
        encoder_details = encoder_data.get(enc_name, {})
        status, reason = test_push_pull_flow(enc_name, "audio", encoder_details)
        rtsp_results["audio"][f"{status}"][enc_name] = reason

    print("\n--- Testing Subtitle Encoders ---")
    for enc_name in subtitle_encoders:
        encoder_details = encoder_data.get(enc_name, {})
        status, reason = test_push_pull_flow(enc_name, "subtitle", encoder_details)
        rtsp_results["subtitle"][f"{status}"][enc_name] = reason

    # 3. Save detailed RTSP validation results
    output_file = os.path.join(script_dir, "rtsp_validation_results.json") # 拼接完整路径
    print(f"\nSaving detailed RTSP validation results to {output_file}")
    # 重要：明确指定 encoding='utf-8'
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(rtsp_results, f, indent=2)

    # 4. Calculate statistics
    stats = {}
    for enc_type in ["video", "audio", "subtitle"]:
        total = len(video_encoders) if enc_type == "video" else len(audio_encoders) if enc_type == "audio" else len(subtitle_encoders)
        push_fail_count = len(rtsp_results[enc_type]["push_failed"])
        pull_fail_count = len(rtsp_results[enc_type]["pull_failed"])
        pull_success_count = len(rtsp_results[enc_type]["pull_success"])
        stats[enc_type] = {
            "total": total,
            "push_failed": push_fail_count,
            "pull_failed": pull_fail_count,
            "pull_success": pull_success_count
        }

    print("\nRTSP push/pull validation complete.")
    print(f"Video: Total={stats['video']['total']}, PushFailed={stats['video']['push_failed']}, PullFailed={stats['video']['pull_failed']}, PullSuccess={stats['video']['pull_success']}")
    print(f"Audio: Total={stats['audio']['total']}, PushFailed={stats['audio']['push_failed']}, PullFailed={stats['audio']['pull_failed']}, PullSuccess={stats['audio']['pull_success']}")
    print(f"Subtitle: Total={stats['subtitle']['total']}, PushFailed={stats['subtitle']['push_failed']}, PullFailed={stats['subtitle']['pull_failed']}, PullSuccess={stats['subtitle']['pull_success']}")

    # 5. Print summary of failures/successes
    print("\n--- Summary ---")
    for enc_type in ["video", "audio", "subtitle"]:
        print(f"  {enc_type.capitalize()}:")
        for status_key in ["push_failed", "pull_failed", "pull_success"]: # Order by success level
            count = stats[enc_type][status_key]
            if count > 0:
                print(f"    {status_key.replace('_', ' ').title()}: {count}")
                # Optionally list names:
                # for name in rtsp_results[enc_type][status_key]:
                #     print(f"      - {name}")

    # 6. Print final statistics table
    print("\n--- Final Statistics Table ---")
    print(f"{'Type':<10} {'Total':<6} {'PushFail':<8} {'PullFail':<8} {'PullSuc':<7}")
    print("-" * 40)
    for enc_type in ["video", "audio", "subtitle"]:
        stat = stats[enc_type]
        print(f"{enc_type.capitalize():<10} {stat['total']:<6} {stat['push_failed']:<8} {stat['pull_failed']:<8} {stat['pull_success']:<7}")

if __name__ == "__main__":
    main()