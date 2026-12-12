import socket
import struct
import time
import cv2
import numpy as np
from datetime import datetime
import os
import threading
import queue

CAM_IP = "192.168.10.1"
CMD_PORT = 10104

# Commands
GET_UDP_INFO = b'1TEG\x0b\x00\x0c\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
GET_STREAM = b'2TEG\x01\x00\x1c\x00\x01\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00\x08\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00'

def get_local_ip(target_ip):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((target_ip, 1))
        local_ip = s.getsockname()[0]
    except Exception:
        local_ip = "0.0.0.0"
    finally:
        s.close()
    return local_ip

def receive_loop(sock, frame_queue):
    current_frame_index = -1
    packets = {}
    
    while True:
        try:
            data, addr = sock.recvfrom(65536)
            if data.startswith(b'2TEG'):
                cmd = struct.unpack('<H', data[4:6])[0]
                if cmd == 3:
                    if len(data) >= 24:
                        data_len = struct.unpack('<H', data[6:8])[0]
                        frame_index = struct.unpack('<H', data[16:18])[0]
                        packet_index = struct.unpack('<H', data[18:20])[0]
                        image_data_len = struct.unpack('<I', data[20:24])[0]
                        
                        offset = 8 + data_len - image_data_len
                        if offset >= 24 and offset + image_data_len <= len(data):
                            payload = data[offset : offset + image_data_len]
                        else:
                            payload = data[-image_data_len:] if image_data_len > 0 else b''
                        
                        if frame_index != current_frame_index:
                            if len(packets) > 0:
                                sorted_payloads = [packets[k] for k in sorted(packets.keys())]
                                assembled_frame = b''.join(sorted_payloads)
                                
                                if len(assembled_frame) > 2 and assembled_frame[0] == 0xFF and assembled_frame[1] == 0xD8:
                                    if frame_queue.full():
                                        try:
                                            frame_queue.get_nowait()
                                        except queue.Empty:
                                            pass
                                    frame_queue.put(assembled_frame)
                                    
                            current_frame_index = frame_index
                            packets = {}
                            
                        packets[packet_index] = payload
        except Exception as e:
            pass

def main():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    # Increase UDP receive buffer to prevent dropping packets
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024 * 8)
    except Exception:
        pass
        
    sock.bind(("0.0.0.0", 0))
    sock.settimeout(2.0)
    
    local_port = sock.getsockname()[1]
    local_ip = get_local_ip(CAM_IP)
    
    print(f"Initializing connection to {CAM_IP}")
    cam_port = None
    
    while True:
        try:
            print(f"Sending GET_UDP_INFO to {CAM_IP}:{CMD_PORT}...")
            sock.sendto(GET_UDP_INFO, (CAM_IP, CMD_PORT))
            data, addr = sock.recvfrom(4096)
            if data.startswith(b'1TEG'):
                if len(data) >= 36:
                    extracted_port = struct.unpack('>H', data[34:36])[0]
                    print(f"Received GET_UDP_INFO response. Extracted cam port: {extracted_port}, addr port: {addr[1]}")
                    cam_port = addr[1] if addr[1] != CMD_PORT else extracted_port
                    break
        except socket.timeout:
            print("Timeout waiting for GET_UDP_INFO response. Retrying...")
            continue
        except Exception as e:
            print(f"Error during init: {e}")
            time.sleep(1)

    print(f"Camera stream port is {cam_port}")
    
    teg_header = b'1TEG' + struct.pack('<HH', 0x0D, 40)
    udp_info_unknown = b'\x00' * 18
    udp_info_port = struct.pack('>H', local_port)
    udp_info_ip = socket.inet_aton(local_ip)
    
    unknown2 = b'\x09'
    password_hash = b'9e8040834b3a'
    align = b'\x00\x00\x00'
    
    set_udp_info = teg_header + udp_info_unknown + udp_info_port + udp_info_ip + unknown2 + password_hash + align
    
    print(f"Sending SET_UDP_INFO to {CAM_IP}:{cam_port} with local IP {local_ip}:{local_port}")
    sock.sendto(set_udp_info, (CAM_IP, cam_port))
    
    print("Sending GET_STREAM...")
    sock.sendto(GET_STREAM, (CAM_IP, cam_port))
    
    # We remove the timeout so the receive thread can block on recvfrom without throwing exceptions constantly
    sock.settimeout(None)
    
    frame_queue = queue.Queue(maxsize=2)
    threading.Thread(target=receive_loop, args=(sock, frame_queue), daemon=True).start()
    
    last_heartbeat = time.time()
    cv2.namedWindow('IWFCam Feed', cv2.WINDOW_NORMAL)
    
    rotation_state = 0 
    recording = False
    video_writer = None
    frame = None
    
    print("Starting stream reception loop.")
    print("Controls:")
    print("  'q' - Quit")
    print("  'r' - Rotate feed")
    print("  's' - Take snapshot")
    print("  'v' - Toggle video recording")
    
    while True:
        current_time = time.time()
        if current_time - last_heartbeat > 5.0:
            try:
                sock.sendto(GET_STREAM, (CAM_IP, cam_port))
            except Exception:
                pass
            last_heartbeat = current_time

        try:
            assembled_frame = frame_queue.get(timeout=0.05)
            np_arr = np.frombuffer(assembled_frame, dtype=np.uint8)
            decoded_frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
            
            if decoded_frame is not None:
                frame = decoded_frame
                
                if rotation_state == 1:
                    frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
                elif rotation_state == 2:
                    frame = cv2.rotate(frame, cv2.ROTATE_180)
                elif rotation_state == 3:
                    frame = cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
                    
                cv2.imshow('IWFCam Feed', frame)
                
                if recording and video_writer is not None:
                    video_writer.write(frame)
        except queue.Empty:
            pass
            
        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        elif key == ord('r'):
            rotation_state = (rotation_state + 1) % 4
            print(f"Rotation changed to {rotation_state * 90} degrees")
        elif key == ord('s'):
            filename = datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")[:-3] + ".jpg"
            if frame is not None:
                cv2.imwrite(filename, frame)
                print(f"Snapshot saved to {filename}")
        elif key == ord('v'):
            if not recording:
                filename = datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")[:-3] + ".mp4"
                if frame is not None:
                    h, w = frame.shape[:2]
                    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
                    video_writer = cv2.VideoWriter(filename, fourcc, 24.0, (w, h))
                    recording = True
                    print(f"Started recording to {filename}")
            else:
                recording = False
                if video_writer is not None:
                    video_writer.release()
                    video_writer = None
                print("Stopped recording.")

    if video_writer is not None:
        video_writer.release()
    cv2.destroyAllWindows()
    # Let the daemon thread die with the process

if __name__ == "__main__":
    main()
