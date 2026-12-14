"""Hospital queries shared by the home, search, detail and history pages."""

# One SELECT shared by the home, search and detail pages
BASE_SELECT = """
    SELECT
        m.hospital,                                            -- 0
        MIN(m.city) AS city,                                   -- 1
        STRING_AGG(DISTINCT m.major, ', ') AS majors,          -- 2
        o.address,                                             -- 3
        o.telp,                                                -- 4
        o.ratings,                                             -- 5
        o.review,                                              -- 6
        o.closeday,                                            -- 7
        o.openhour,                                            -- 8
        o.url,                                                 -- 9
        o.w_score,                                             -- 10
        o.picurl,                                              -- 11
        STRING_AGG(DISTINCT j.certification, ', ') AS certification,  -- 12
        BOOL_OR(j.hospital IS NOT NULL) AS is_jci,             -- 13
        o.latitude,                                            -- 14
        o.longitude                                            -- 15
    FROM hospitals m
    LEFT JOIN malaysia_output o ON LOWER(TRIM(m.hospital)) = LOWER(TRIM(o.hospital))
    LEFT JOIN jci_hospitals j ON LOWER(TRIM(m.hospital)) = LOWER(TRIM(j.hospital))
"""

GROUP_BY = """
    GROUP BY m.hospital, o.address, o.telp, o.ratings, o.review, o.closeday,
             o.openhour, o.url, o.w_score, o.picurl, o.latitude, o.longitude
"""

# Sort choices for the home page list (fixed SQL, never built from user input)
TOP_SORTS = {
    "w_score": "o.w_score DESC NULLS LAST, o.review DESC NULLS LAST",
    "popularity": "o.review DESC NULLS LAST, o.ratings DESC NULLS LAST",
    "top_rated": "o.ratings DESC NULLS LAST, o.review DESC NULLS LAST",
}


def format_phone(value):
    """The database stores phone numbers as numbers (60374919191.0); show digits only."""
    if value is None or value == "":
        return None
    try:
        return str(int(float(value)))
    except (TypeError, ValueError):
        return str(value)


def row_to_hospital(row):
    return {
        "name": row[0],
        "city": row[1],
        "majors": row[2],
        "address": row[3],
        "telp": format_phone(row[4]),
        "rating": row[5],
        "reviews_count": row[6],
        "closeday": row[7],
        "openhour": row[8],
        "website": row[9],
        "w_score": row[10],
        "picurl": row[11],
        "certification": row[12],
        "is_jci": row[13],
        "lat": float(row[14]) if row[14] is not None else None,
        "lon": float(row[15]) if row[15] is not None else None,
    }


def fetch_top_hospitals(cur, sort, limit):
    order = TOP_SORTS.get(sort, TOP_SORTS["w_score"])
    cur.execute(
        BASE_SELECT + " WHERE m.hospital IS NOT NULL " + GROUP_BY
        + f" ORDER BY {order}, m.hospital LIMIT %s",
        (limit,),
    )
    return [row_to_hospital(r) for r in cur.fetchall()]


def fetch_all_hospitals(cur):
    cur.execute(BASE_SELECT + " WHERE m.hospital IS NOT NULL " + GROUP_BY)
    return [row_to_hospital(r) for r in cur.fetchall()]


def fetch_hospitals_by_names(cur, names):
    """{name: hospital dict} for the given exact hospital names."""
    names = list(names)
    if not names:
        return {}
    cur.execute(BASE_SELECT + " WHERE m.hospital = ANY(%s) " + GROUP_BY, (names,))
    return {h["name"]: h for h in (row_to_hospital(r) for r in cur.fetchall())}
