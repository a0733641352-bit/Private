# קו חתימה על העצומה (ימות המשיח)

## התקנה
1. **Neon**: צרו פרויקט חינמי והעתיקו את מחרוזת החיבור.
2. **GitHub**: העלו את הקבצים למאגר פרטי.
3. **Render** (Web Service):
   - Build: `pip install -r requirements.txt`
   - Start: `uvicorn app:app --host 0.0.0.0 --port $PORT`
   - משתנים: `DATABASE_URL`, `API_SECRET`, `ADMIN_KEY` (שתי מחרוזות אקראיות, ארוכות ושונות, באותיות ובספרות)
   - רשות: `MAX_PER_PHONE` (2), `MINUTES_BEFORE` (60), `MINUTES_AFTER` (30)
4. **ימות המשיח**, קובץ `ext.ini` בשלוחה:
```
type=api
api_link=https://YOUR-APP.onrender.com/yemot
api_add_0=secret=הערך_של_API_SECRET
```

## הורדת החתימות
`https://YOUR-APP.onrender.com/export?key=ADMIN_KEY`
ההקלטות נשמרות בימות בתיקייה `Atzuma`.

## לפני פרסום
- בצעו שיחת בדיקה מלאה: הקראה, הקלטה, אישור והורדה.
- Render החינמי נרדם; השיחה הראשונה עלולה להיכשל. כדאי לשקול שירות בתשלום בזמן הקמפיין.
- הקראת TTS צורכת יחידות. אפשר להקליט את העצומה בקול אנושי ולהחליף בקוד את הטקסט בקובץ (`f-`).
- פרטיות: ציינו מי אוסף את החתימות, למי יימסרו ומתי יימחקו, והגבילו את הגישה לקובץ.
