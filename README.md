# MYRA database API (GitHub storage)

## Setup
1. GitHub pe **private** repo `myra-data` banao, "Add a README" tick karke.
2. Token: GitHub → Settings → Developer settings → Fine-grained tokens → sirf `myra-data` repo →
   Permissions → **Contents: Read and write**.
3. Is folder ki files ek alag private repo `myra-db-api` mein daalo.
4. Render → New → Web Service → `myra-db-api` repo. Build: `pip install -r requirements.txt`, Start: `python server.py`, plan Free.
5. Environment: `API_KEY` (32+ random characters), `GITHUB_TOKEN`, `GITHUB_REPO=username/myra-data`.
6. `https://YOUR-SERVICE.onrender.com/health` kholo: `{"ok": true, ...}` aana chahiye.

Bot ke `.env` mein: `DB_API_URL=https://YOUR-SERVICE.onrender.com` aur `DB_API_KEY=` wahi key.

## Limits
- Ye asli database nahi hai. Data har 30 second (badlav hone pe) GitHub pe jata hai; crash mein aakhri kuch second ja sakte hain.
- Ek hi instance chalao.
- Free service so jaye to agli request pe jaagne mein lagbhag 1 minute lagta hai.
- `/health` mein `save_ok: false` ho to token/repo check karo aur Render logs dekho.
