import requests
from requests.auth import HTTPDigestAuth
import sqlite3
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed

def fetch_camera_data():
    """
    Récupère les informations des caméras depuis la base de données.
    """
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    query = '''
    SELECT ms.hostname AS ip, e.camera_port AS port
    FROM machine_status AS ms
    JOIN equipment AS e ON ms.id = e.machine_id
    WHERE e.camera_port IN (841, 851, 861, 871)
    AND ms.consecutive_failures = 0
    AND e.consecutive_ping_failures = 0
    AND ms.maintenance = 0;
    '''
    cursor.execute(query)
    results = cursor.fetchall()
    conn.close()
    return results

def process_camera(ip, port, username="", passwords=["", ""]):
    """
    Vérifie si une caméra utilise le codec MJPEG et retourne les informations.
    """
    device_info_url = f"http://{ip}:{port}/ISAPI/Streaming/channels"
    for password in passwords:
        try:
            response = requests.get(device_info_url, auth=HTTPDigestAuth(username, password), timeout=5)
            if response.status_code == 200:
                # Analyse XML
                root = ET.fromstring(response.content)
                namespaces = {'ns': 'http://www.hikvision.com/ver20/XMLSchema'}
                streaming_channels = root.findall('ns:StreamingChannel', namespaces)

                results = []
                for channel in streaming_channels:
                    video_elem = channel.find('ns:Video', namespaces)
                    if video_elem is not None:
                        video_codec_elem = video_elem.find('ns:videoCodecType', namespaces)
                        if video_codec_elem is not None and video_codec_elem.text == "MJPEG":
                            channel_id = channel.find('ns:id', namespaces).text if channel.find('ns:id', namespaces) is not None else "Unknown"
                            print(channel_id)
                            results.append({"ip": ip, "port": port, "channel": channel_id})
                return results
        except requests.exceptions.RequestException:
            continue  # Passer au mot de passe suivant en cas d'erreur
    return []

def fetch_mjpeg_cameras():
    """
    Récupère les caméras avec le codec MJPEG en utilisant plusieurs threads.
    """
    camera_data = fetch_camera_data()
    results = []

    with ThreadPoolExecutor(max_workers=20) as executor:
        future_to_camera = {
            executor.submit(process_camera, ip, port): (ip, port)
            for ip, port in camera_data
        }

        for future in as_completed(future_to_camera):
            try:
                data = future.result()
                if data:
                    results.extend(data)
            except Exception as e:
                print(f"Erreur lors du traitement: {e}")

    return results
