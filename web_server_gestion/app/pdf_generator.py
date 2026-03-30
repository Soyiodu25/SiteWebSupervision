import sqlite3
import re  
from io import BytesIO
from datetime import datetime  
from reportlab.lib.pagesizes import landscape, letter  
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle
from flask import send_file

def get_db_connection():
    conn = sqlite3.connect('machine_status.db')
    conn.row_factory = sqlite3.Row  
    return conn

def generate_pdf():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        query = '''
        SELECT 
            m.cube_name, 
            m.avior_id, 
            m.maintenance,
            m.description,          
            m.server_type,          
            e.camera_port,
            m.commentaire           
        FROM 
            machine_status m
        LEFT JOIN 
            equipment e ON m.id = e.machine_id
        '''
        
        cursor.execute(query)
        rows = cursor.fetchall()
        
        cubes = {}
        for row in rows:
            cube_name = row['cube_name'] or ""
            avior_id = row['avior_id'] or ""
            camera_port = row['camera_port']
            description = row['description'] or ""
            server_type = row['server_type'] or ""
            commentaire = row['commentaire'] or ""
            
            modified_cube_name = re.sub(r'CUBE', 'C', cube_name)
            
            if modified_cube_name not in cubes:
                avior_display = avior_id if avior_id != cube_name else 'PAS AVIOR'
                
                cubes[modified_cube_name] = {
                    'Nom': modified_cube_name,
                    'Avior ID': avior_display,
                    'Client / Site': description,
                    'Serveur Eboo': 'PAS de SERVEUR',
                    'Maintenance': row['maintenance'],
                    'Type Serveur': server_type,
                    'Commentaire': commentaire
                }
            
            if camera_port in (59999, 60001):
                cubes[modified_cube_name]['Serveur Eboo'] = f'Serveur Eboo {server_type}' if server_type else 'Serveur Eboo'
        
        def extract_cube_number(cube_name):
            match = re.search(r'\d+', cube_name)
            return int(match.group()) if match else float('inf')
        
        cube_data = []
        dbl_data = []
        
        for cube_name, data in cubes.items():
            (dbl_data if "DBL" in cube_name else cube_data).append(data)
        
        sorted_cubes = sorted(cube_data, key=lambda x: extract_cube_number(x['Nom']))
        sorted_dbls = sorted(dbl_data, key=lambda x: extract_cube_number(x['Nom']))
        
        output = BytesIO()
        pdf_filename = 'Cube.pdf'
        document = SimpleDocTemplate(output, pagesize=landscape(letter))
        
        styles = getSampleStyleSheet()
        elements = []
        
        elements.append(Paragraph('Liste des Cubes et Serveurs', styles['Title']))
        
        current_datetime = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        elements.append(Paragraph(f'Date et Heure: {current_datetime}', styles['Normal']))
        
        table_data = [['Nom', 'Avior ID', 'Client / Site', 'Type Serveur', 'Commentaire']]
        
        for cube_data in sorted_cubes + [[]] + sorted_dbls:
            if cube_data:
                cube_color = colors.red if cube_data['Maintenance'] == 1 else colors.green
                row = [
                    Paragraph(f'<font color="{cube_color}">{cube_data["Nom"]}</font>', styles['Normal']),
                    cube_data['Avior ID'],
                    cube_data['Client / Site'],
                    cube_data['Type Serveur'],
                    cube_data['Commentaire']
                ]
                table_data.append(row)
        
        col_widths = [50, 80, 240, 100, 290]
        table = Table(table_data, colWidths=col_widths)
        
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightblue),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.white),
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
        ]))
        
        elements.append(table)
        document.build(elements)
        
        output.seek(0)
        return send_file(output, download_name=pdf_filename, as_attachment=True)
    
    except Exception as e:
        print(f"Erreur lors de la génération du PDF: {e}")
        return None  
    
    finally:
        conn.close()
