import requests
from requests.auth import HTTPDigestAuth
from datetime import datetime
import pytz
import sqlite3

def update_camera_time():
    # Connexion à la base de données
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    # Requête SQL pour récupérer les IPs des caméras sur le port 8151
    query = '''
    SELECT ms.hostname AS ip, e.camera_port AS port
    FROM machine_status AS ms
    JOIN equipment AS e ON ms.id = e.machine_id
    WHERE e.camera_port = 8151
    AND ms.consecutive_failures = 0
    AND e.consecutive_ping_failures = 0
    AND ms.maintenance = 0;
    '''

    cursor.execute(query)
    results = cursor.fetchall()
    conn.close()

    # Informations d'identification
    username = "r.com"
    password = ""

    # Récupérer l'heure locale en France
    france_timezone = pytz.timezone('Europe/Paris')
    local_time_france = datetime.now(france_timezone)
    local_hour_france = local_time_france.strftime('%H')

    # Payloads pour la mise à jour
    timezone_payload = "CST-1:00:00DST01:00:00,M3.5.0/02:00:00,M10.5.0/03:00:00"
    time_update_payload = f'''<?xml version="1.0" encoding="UTF-8"?>
    <Time>
        <timeMode>NTP</timeMode>
        <timeZone>{timezone_payload}</timeZone>
    </Time>'''

    for ip, port in results:
        url_get_time = f"http://{ip}:{port}/ISAPI/System/time"
        url_set_timezone = f"http://{ip}:{port}/ISAPI/System/time/timeZone"
        url_set_time = f"http://{ip}:{port}/ISAPI/System/time"
        
        print(f"Vérification de l'heure pour {ip} sur le port {port}")
        
        try:
            response = requests.get(url_get_time, auth=HTTPDigestAuth(username, password), timeout=5)
            if response.status_code == 200:
                raw_response = response.text
                local_time_index = raw_response.find("<localTime>") + len("<localTime>")
                local_time_end = raw_response.find("</localTime>")
                device_time = raw_response[local_time_index:local_time_end]
                
                device_hour = datetime.fromisoformat(device_time[:-6]).strftime('%H')
                
                if device_hour != local_hour_france:
                    print(f"Mise à jour nécessaire pour {ip}")
                    
                    headers = {'Content-Type': 'application/xml; charset="UTF-8"'}
                    
                    put_timezone = requests.put(url_set_timezone, auth=HTTPDigestAuth(username, password), data=timezone_payload, headers=headers, timeout=10)
                    if put_timezone.status_code == 200:
                        print(f"Fuseau horaire mis à jour pour {ip}")
                    else:
                        print(f"Erreur mise à jour fuseau horaire {ip}: {put_timezone.status_code}")
                    
                    put_time = requests.put(url_set_time, auth=HTTPDigestAuth(username, password), data=time_update_payload, headers=headers, timeout=10)
                    if put_time.status_code == 200:
                        print(f"Heure mise à jour pour {ip}")
                    else:
                        print(f"Erreur mise à jour heure {ip}: {put_time.status_code}")
            else:
                print(f"Erreur récupération heure {ip}: {response.status_code}")
        
        except requests.RequestException as e:
            print(f"Erreur pour {ip}: {e}")

update_camera_time()
