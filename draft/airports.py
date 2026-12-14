# jejes notes: fetch airports, iata code, country code, and coordinates

import csv
import io
import requests
import psycopg2

CSV_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
TARGET_COUNTRIES = {
    "AF", "AM", "AZ", "BH", "BD", "BT", "BN", "KH", "CN", "GE", 
    "HK", "IN", "ID", "IR", "IQ", "IL", "JP", "JO", "KZ", "KP", 
    "KR", "KW", "KG", "LA", "LB", "MO", "MY", "MV", "MN", "MM", 
    "NP", "OM", "PK", "PS", "PH", "QA", "SA", "SG", "LK", "SY", 
    "TW", "TJ", "TH", "TR", "TM", "AE", "UZ", "VN", "YE"
}

DB_CONFIG = {
    "dbname": "mock",
    "user": "postgres",
    "password": "jesselyn",
    "host": "localhost",
    "port": "5432"
}

def seed_airports_postgres():
    print("Downloading global airport dataset...")
    response = requests.get(CSV_URL)
    response.raise_for_status()
    
    f = io.StringIO(response.text)
    reader = csv.DictReader(f)
    
    conn = psycopg2.connect(**DB_CONFIG)
    cursor = conn.cursor()
    
    count = 0
    for row in reader:
        iso = row.get("iso_country")
        iata = row.get("iata_code")
        ap_type = row.get("type")
        
        if iso in TARGET_COUNTRIES and iata and ap_type in ["large_airport", "medium_airport"]:
            category = "international" if ap_type == "large_airport" else "domestic"
            
            insert_query = """
                INSERT INTO airports (id, name, city, country, iso_country, category, latitude, longitude)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    name = EXCLUDED.name,
                    category = EXCLUDED.category,
                    latitude = EXCLUDED.latitude,
                    longitude = EXCLUDED.longitude;
            """
            
            cursor.execute(insert_query, (
                iata,
                row.get("name"),
                row.get("municipality"),
                iso,
                iso,
                category,
                float(row.get("latitude_deg") or 0),
                float(row.get("longitude_deg") or 0)
            ))
            count += 1

    conn.commit()
    cursor.close()
    conn.close()
    print(f"✅ Successfully seeded {count} commercial airports into PostgreSQL!")

if __name__ == "__main__":
    seed_airports_postgres()