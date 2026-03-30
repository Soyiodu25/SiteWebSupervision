import sqlite3

# Fonction pour réinitialiser les tentatives consécutives à zéro pour un cube spécifique
def reset_consecutive_failures(hostname):
    db = sqlite3.connect('machine_status.db')
    cursor = db.cursor()
    cursor.execute('UPDATE machine_status SET r4 = 1 WHERE hostname = ?', (hostname,))
    db.commit()
    cursor.close()
    db.close()

# Exemple d'utilisation : réinitialiser les tentatives consécutives pour le cube "cube105.eboo.link"
reset_consecutive_failures("cubedsf1552.eboo.link")
