# jejes note: update data nearest airport from hospital (domestic and international)

import psycopg2

DB_CONFIG = {
    "dbname": "mock",
    "user": "postgres",
    "password": "jesselyn",
    "host": "localhost",
    "port": "5432"
}

def update_airports():
    conn = psycopg2.connect(**DB_CONFIG)
    cursor = conn.cursor()
    
    # Fetch hospitals that have coordinates but are missing the international airport link
    cursor.execute("""
        SELECT ctid, hospital, latitude, longitude 
        FROM malaysia_output 
        WHERE latitude IS NOT NULL AND longitude IS NOT NULL 
          AND nearest_international_airport_id IS NULL;
    """)
    hospitals = cursor.fetchall()
    
    print(f"Found {len(hospitals)} hospitals with coordinates to map airports for...")
    
    for hosp in hospitals:
        row_id, hospital_name, lat, lon = hosp
        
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
        
        nearest = res_nearest[0] if res_nearest else None
        nearest_dom = res_domestic[0] if res_domestic else None
        nearest_int = res_international[0] if res_international else None
        
        # Update the database rows with the three airport types
        update_query = """
            UPDATE malaysia_output 
            SET nearest_airport_id = %s, 
                nearest_domestic_airport_id = %s, 
                nearest_international_airport_id = %s
            WHERE ctid = %s;
        """
        cursor.execute(update_query, (nearest, nearest_dom, nearest_int, row_id))
        conn.commit()
        
        print(f"Updated: {hospital_name}")
        print(f"   -> Nearest: {nearest} | Domestic: {nearest_dom} | International: {nearest_int}\n")

    cursor.close()
    conn.close()
    print("✅ All hospitals successfully updated with multi-airport routing!")

if __name__ == "__main__":
    update_airports()