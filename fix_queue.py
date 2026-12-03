import sqlite3

conn = sqlite3.connect("database.db")

cursor = conn.execute("""
    UPDATE appointments
    SET status = 'Waiting'
    WHERE token = 126
    AND status = 'Consulting'
""")

conn.commit()

print("Updated records:", cursor.rowcount)

conn.close()