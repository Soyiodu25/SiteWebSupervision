import requests
from requests.auth import HTTPDigestAuth
import xml.etree.ElementTree as ET
import sqlite3

# Namespace utilisé dans le fichier XML
NAMESPACE = {'ns': 'http://www.hikvision.com/ver20/XMLSchema'}

USERNAME = ""
PASSWORDS = ["", ""]

def fetch_camera_notifications():
    """
    Récupère les notifications des caméras depuis la base de données et renvoie les résultats.
    """
    results = []

    # Connexion à la base de données
    conn = sqlite3.connect('machine_status.db')
    cursor = conn.cursor()

    # Requête SQL pour récupérer les IPs et les ports des caméras filtrés
    query = '''
    SELECT ms.hostname AS ip, e.camera_port AS port
    FROM machine_status AS ms
    JOIN equipment AS e ON ms.id = e.machine_id
    WHERE e.camera_port IN (941, 951, 961, 971)
    AND ms.consecutive_failures = 0
    AND e.consecutive_ping_failures = 0
    AND ms.maintenance = 0;
    '''

    # Exécuter la requête
    cursor.execute(query)
    cameras = cursor.fetchall()
    conn.close()

    for camera in cameras:
        ip, port = camera
        url = f"http://{ip}:{port}/ISAPI/Intelligent/channels/2/behaviorRule/1/notifications"

        # Essayer d'obtenir les notifications avec chaque mot de passe
        xml_content = None
        for password in PASSWORDS:
            xml_content = fetch_xml_from_url(url, USERNAME, password)
            if xml_content:  # Si la récupération a réussi avec ce mot de passe
                break  # Arrête d'essayer d'autres mots de passe

        # Si xml_content est None, cela signifie qu'on n'a pas pu se connecter, donc on ne comptabilise pas la caméra
        if xml_content:
            notifications = parse_xml(xml_content)
            if notifications:  # Vérifie si des notifications sont manquantes ou incomplètes
                results.append({'ip': ip, 'port': port, 'notifications': notifications})
                # Mise à jour automatique des règles si notifications incomplètes
                mettre_a_jour_regles(ip, port, xml_content)

    return results


def fetch_xml_from_url(url, username, password):
    """ 
    Récupère les données XML à partir de l'URL fournie en utilisant l'authentification digest.
    """
    try:
        response = requests.get(url, auth=HTTPDigestAuth(username, password), timeout=5)
        
        # Si le code de réponse est 401 (Unauthorized), ou tout autre code non 200
        if response.status_code != 200:
            print(f"Erreur {response.status_code} lors de la récupération du fichier XML pour {url}.")
            return None

        return response.content
    except requests.exceptions.RequestException as e:
        print(f"Erreur lors de la récupération du fichier XML : {e}")
        return None


def parse_xml(xml_content):
    """ 
    Analyse le contenu XML et vérifie si chaque RuleInfo contient toutes les notifications attendues.
    Ne retourne que les règles manquantes ou incomplètes.
    """
    notifications_incompletes = []
    root = ET.fromstring(xml_content)

    # Recherche de tous les noeuds RuleInfo
    rule_infos = root.findall('ns:RuleList/ns:RuleInfo', NAMESPACE)
    
    for rule_info in rule_infos:
        rule_id = rule_info.find('ns:ruleId', NAMESPACE).text
        event_trigger_notifications = rule_info.findall('ns:EventTriggerNotificationList/ns:EventTriggerNotification', NAMESPACE)
        
        # Collecte des notifications pour cette règle
        notifications_for_rule = []
        for notification in event_trigger_notifications:
            notification_data = {
                'id': notification.find('ns:id', NAMESPACE).text,
                'notificationMethod': notification.find('ns:notificationMethod', NAMESPACE).text,
                'notificationRecurrence': notification.find('ns:notificationRecurrence', NAMESPACE).text
            }
            output_io_port_id = notification.find('ns:outputIOPortID', NAMESPACE)
            if output_io_port_id is not None:
                notification_data['outputIOPortID'] = output_io_port_id.text
            
            notifications_for_rule.append(notification_data)
        
        # Vérifie si toutes les notifications attendues sont présentes
        if not verifier_notifications(notifications_for_rule):
            notifications_incompletes.append({'rule_id': rule_id, 'status': 'Incomplète', 'notifications': notifications_for_rule})

    return notifications_incompletes

def verifier_notifications(notifications):
    """ 
    Vérifie si toutes les notifications attendues sont dans les notifications analysées.
    """
    expected_notifications = [
        {
            'id': 'center',
            'notificationMethod': 'center',
            'notificationRecurrence': 'beginning'
        },
        {
            'id': 'IO-1',
            'notificationMethod': 'IO',
            'outputIOPortID': '1',
            'notificationRecurrence': 'beginning'
        },
        {
            'id': 'IO-2',
            'notificationMethod': 'IO',
            'outputIOPortID': '2',
            'notificationRecurrence': 'beginning'
        }
    ]
    
    for attendu in expected_notifications:
        if not any(est_notification_correspondante(n, attendu) for n in notifications):
            return False
    return True

def est_notification_correspondante(analysee, attendue):
    """ 
    Vérifie si tous les champs de la notification attendue correspondent à la notification analysée.
    """
    for cle, valeur in attendue.items():
        if analysee.get(cle) != valeur:
            return False
    return True

def construire_xml(rule_count):
    """ 
    Construit le XML pour mettre à jour les règles existantes.
    """
    xml_structure = f"""<?xml version="1.0" encoding="UTF-8"?>
<RuleNotification xmlns="http://www.hikvision.com/ver20/XMLSchema" version="2.0">
    <sid>1</sid>
    <RuleList>"""
    
    # Ajout de la structure pour chaque règle existante
    for rule in range(1, rule_count + 1):  # Récupérer le nombre de règles dynamiquement
        xml_structure += f"""
        <RuleInfo>
            <ruleId>{rule}</ruleId>
            <EventTriggerNotificationList xmlns="">"""
        
        # Ajout des notifications fixes
        xml_structure += f"""
                <EventTriggerNotification>
                    <id>center</id>
                    <notificationMethod>center</notificationMethod>
                    <notificationRecurrence>beginning</notificationRecurrence>
                </EventTriggerNotification>
                <EventTriggerNotification>
                    <id>IO-1</id>
                    <notificationMethod>IO</notificationMethod>
                    <outputIOPortID>1</outputIOPortID>
                    <notificationRecurrence>beginning</notificationRecurrence>
                </EventTriggerNotification>
                <EventTriggerNotification>
                    <id>IO-2</id>
                    <notificationMethod>IO</notificationMethod>
                    <outputIOPortID>2</outputIOPortID>
                    <notificationRecurrence>beginning</notificationRecurrence>
                </EventTriggerNotification>
        """
        
        xml_structure += """
            </EventTriggerNotificationList>
        </RuleInfo>"""
    
    xml_structure += """
    </RuleList>
</RuleNotification>"""
    
    return xml_structure

def mettre_a_jour_regles(ip, port, xml_content):
    """ 
    Met à jour les règles pour une caméra donnée.
    """
    # Compte le nombre de règles existantes à partir du contenu XML
    root = ET.fromstring(xml_content)
    rule_infos = root.findall('ns:RuleList/ns:RuleInfo', NAMESPACE)
    rule_count = len(rule_infos)

    url = f"http://{ip}:{port}/ISAPI/Intelligent/channels/2/behaviorRule/1/notifications"  # URL de mise à jour
    xml_data = construire_xml(rule_count)  # Appel de la fonction pour générer le XML

    try:
        response = requests.put(url, data=xml_data, headers={"Content-Type": "application/xml"}, auth=HTTPDigestAuth(USERNAME, PASSWORDS[0]))
        response.raise_for_status()  # Vérifie si la requête a réussi
        print(f"Mise à jour réussie pour {ip}:{port}")
        return True
    except requests.exceptions.RequestException as e:
        print(f"Erreur lors de la mise à jour des règles sur {ip}:{port} : {e}")
        return False
