import io
p = r"D:\code\sayvors\deck\seed_healthy_demo.py"
lines = io.open(p, encoding="utf-8").read().splitlines()
for i, l in enumerate(lines):
    if '"Corniche": {' in l:
        print("corniche at", i + 1, repr(lines[i:i + 4]))
        # remove the duplicate reviews line if present
        if l.strip().startswith('"Corniche"') and i + 1 < len(lines) and lines[i + 1].strip() == '"reviews": [' and i + 2 < len(lines) and lines[i + 2].strip() == '"reviews": [':
            del lines[i + 2]
            print("removed duplicate at", i + 3)
        break
io.open(p, "w", encoding="utf-8").write("\n".join(lines) + "\n")
