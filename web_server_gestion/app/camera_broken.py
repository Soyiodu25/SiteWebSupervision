import requests
import numpy as np
import cv2
from requests.auth import HTTPDigestAuth
import tensorflow as tf
from concurrent.futures import ThreadPoolExecutor, as_completed
import sqlite3

# Charger le modèle pré-entraîné (ex: MobileNetV2)
model = tf.keras.applications.MobileNetV2(weights='imagenet')

def preprocess_image(image):
    image = cv2.resize(image, (224, 224))
    image = tf.keras.applications.mobilenet_v2.preprocess_input(image)
    return np.expand_dims(image, axis=0)

def is_camera_broken(image_url, username, password):
    try:
        response = requests.get(image_url, auth=HTTPDigestAuth(username, password), timeout=10)
        response.raise_for_status()
    except requests.HTTPError as e:
        if response.status_code in [401, 403]:
            if password == "":
                return is_camera_broken(image_url, username, "")
            return False
        return None

    image = cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        return True

    processed_image = preprocess_image(image)
    predictions = model.predict(processed_image)
    decoded_predictions = tf.keras.applications.mobilenet_v2.decode_predictions(predictions, top=3)[0]

    for _, label, _ in decoded_predictions:
        if label in ["", ""]:
            return True

    gray_image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
    laplacian_variance = cv2.Laplacian(gray_image, cv2.CV_64F).var()

    if laplacian_variance < 100:
        return True

    return False

def check_cameras(camera_list):
    results = {}
    with ThreadPoolExecutor(max_workers=20) as executor:
        future_to_camera = {executor.submit(is_camera_broken, url, username, password): (url, username, password) for url, username, password in camera_list}
        for future in as_completed(future_to_camera):
            url, username, password = future_to_camera[future]
            try:
                result = future.result()
                if result is not None:
                    results[url] = result
            except Exception as e:
                results[url] = None

    return results

def get_cameras():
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

def check_broken_camera_logic():
    camera_data = get_cameras()
    camera_list = [(f"http://{ip}:{port}/ISAPI/Streaming/channels/101/picture", "", "") for ip, port in camera_data]
    camera_list += [
(f"http://{ip}:{port}/ISAPI/Streaming/channels/201/picture", "", "") 
        for ip, port in camera_data
    ]


    results = check_cameras(camera_list)
    broken_cameras = [url for url, status in results.items() if status is True]

    return broken_cameras
