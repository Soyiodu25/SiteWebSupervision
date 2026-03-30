import sqlite3
from datetime import datetime

def get_all_machine_ids(db_path):
    # Connexion à la base de données
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # Récupérer tous les IDs des machines
    cursor.execute('SELECT id FROM machine_status')
    machine_ids = [row[0] for row in cursor.fetchall()]

    conn.close()
    return machine_ids

def insert_equipment_data(machine_id, db_path):
    # Connexion à la base de données
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # Données à insérer
    current_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    equipment_data = [
        (machine_id, "Camera 1", "841", "2024-07-22 14:41:25", None, 0, 0, 0, 0, 0),
        (machine_id, "Camera 2", "851", "2024-07-22 14:41:25", None, 0, 0, 0, 0, 0),
        (machine_id, "Camera 3", "861", "2024-07-22 14:41:25", None, 0, 0, 0, 0, 0),
        (machine_id, "Centrale", "8151", "2024-07-22 14:41:26", None, 0, 0, 0, 0, 0),
        (machine_id, "Camera 4", "871", None, None, 0, 0, 0, 0, 0),
        (machine_id, "Eboo pc", "59999", None, None, 0, 0, 0, 0, 0),
        (machine_id, "Eboo portable", "60001", None, None, 0, 0, 0, 0, 0)
    ]

    # Insertion des données
    try:
        cursor.executemany('''
            INSERT INTO equipment (machine_id, camera_name, camera_port, last_checked, incident_date, consecutive_ping_failures, r1, r2, r3, r4)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', equipment_data)

        conn.commit()
        print(f"Données insérées avec succès pour la machine {machine_id}.")
    except sqlite3.Error as e:
        print(f"Erreur lors de l'insertion des données pour la machine {machine_id} : {e}")
    finally:
        conn.close()

# Chemin vers votre base de données machine_status.db
db_path = 'machine_status.db'

# Récupérer tous les IDs des machines
machine_ids = get_all_machine_ids(db_path)

# Insérer les données d'équipements pour chaque machine
for machine_id in machine_ids:
    insert_equipment_data(machine_id, db_path)
