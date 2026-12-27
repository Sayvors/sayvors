import io
p = r"D:\code\sayvors\deck\seed_healthy_demo.py"
s = io.open(p, encoding="utf-8").read()
old = '''    "Downtown": [
        (2, "Rami L.", "Fries were cold and the order took forever. Staff apologised but the service needs work.",
         "We're sorry your fries arrived cold and the order took so long, Rami. That's not the experience we want for you — we've flagged it with the kitchen and would love to make it right on your next order.", "pending_approval"),
    ],'''
new = "    \"Downtown\": [],"
assert old in s, "pattern not found"
s = s.replace(old, new, 1)
io.open(p, "w", encoding="utf-8").write(s)
print("fixed")
