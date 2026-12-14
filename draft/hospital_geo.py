# jejes notes: update data hospital coordinates, and nearest airports from hospital (nearest overall, domestic and international)

import time
import psycopg2
from geopy.geocoders import Nominatim
from geopy.exc import GeocoderTimedOut

DB_CONFIG = {
    "dbname": "mock",
    "user": "postgres",
    "password": "your_password",
    "host": "localhost",
    "port": "5432"
}

def find_all_three_airports(cursor, lat, lon):
    """Finds the absolute nearest, nearest domestic, and nearest international airports."""
    
    # 1. Absolute Nearest Airport
    cursor.execute("""
        SELECT id FROM airports 
        ORDER BY (POWER(latitude - %s, 2) + POWER(longitude - %s, 2)) ASC LIMIT 1;
    """, (lat, lon))
    res_nearest = cursor.fetchone()
    
    # 2. Nearest Domestic Airport
    cursor.execute("""
        SELECT id FROM airports WHERE category = 'domestic'
        ORDER BY (POWER(latitude - %s, 2) + POWER(longitude - %s, 2)) ASC LIMIT 1;
    """, (lat, lon))
    res_domestic = cursor.fetchone()
    
    # 3. Nearest International Airport
    cursor.execute("""
        SELECT id FROM airports WHERE category = 'international'
        ORDER BY (POWER(latitude - %s, 2) + POWER(longitude - %s, 2)) ASC LIMIT 1;
    """, (lat, lon))
    res_international = cursor.fetchone()
    
    return (
        res_nearest[0] if res_nearest else None,
        res_domestic[0] if res_domestic else None,
        res_international[0] if res_international else None
    )

def geocode_hospitals():
    conn = psycopg2.connect(**DB_CONFIG)
    cursor = conn.cursor()
    
    geolocator = Nominatim(user_agent="medical_portal_student_project_v1")
    
    cursor.execute("""
        SELECT ctid, hospital, address, city 
        FROM malaysia_output 
        WHERE latitude IS NULL OR longitude IS NULL;
    """)
    hospitals = cursor.fetchall()
    
    print(f"Found {len(hospitals)} hospitals to process...")
    
    for hosp in hospitals:
        row_id, hospital_name, address, city = hosp
        
        query_candidates = [
            f"{address}, {city}, Malaysia",
            f"{hospital_name}, {city}, Malaysia"
        ]
        
        location = None
        for q in query_candidates:
            try:
                location = geolocator.geocode(q, timeout=10)
                if location:
                    break
                time.sleep(1)
            except GeocoderTimedOut:
                time.sleep(2)
        
        if location:
            lat = location.latitude
            lon = location.longitude
            
            # Get all three airport codes
            nearest, nearest_dom, nearest_int = find_all_three_airports(cursor, lat, lon)
            
            # Update database with coordinates and all three airports
            update_query = """
                UPDATE malaysia_output 
                SET latitude = %s, longitude = %s, 
                    nearest_airport_id = %s, 
                    nearest_domestic_airport_id = %s, 
                    nearest_international_airport_id = %s
                WHERE ctid = %s;
            """
            cursor.execute(update_query, (lat, lon, nearest, nearest_dom, nearest_int, row_id))
            conn.commit()
            print(f"-> {hospital_name}")
            print(f"   Coords: ({lat}, {lon})")
            print(f"   Nearest: {nearest} | Domestic: {nearest_dom} | International: {nearest_int}\n")
        else:
            print(f"-> Warning: Could not find coordinates for {hospital_name}\n")
            
        time.sleep(1)

    cursor.close()
    conn.close()
    print("✅ All hospitals processed with multi-airport routing mapping!")

if __name__ == "__main__":
    geocode_hospitals()