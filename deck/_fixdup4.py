import io
p = r"D:\code\sayvors\deck\seed_healthy_demo.py"
s = io.open(p, encoding="utf-8").read()
# Re-insert the two lines that got deleted earlier (between Downtown and Corniche).
needle = '            (4, "Salma D.", "Tasty food and nice location with easy parking. The wait was slightly long on a busy night, but worth it.",\n             "Appreciate you taking the time, Salma! Sorry for the wait on a busy night — we\'re adding staff at peak hours. Glad it was still worth it.", "posted"),\n'
assert needle in s, "needle not found"
# Add the closing Downtown reviews block + Corniche header right after Salma.
insert = needle + '        ],\n    },\n    "Corniche": {\n        "reviews": [\n'
# But only if Corniche header missing
if '"Corniche": {' not in s.split(needle)[1][:50]:
    s = s.replace(needle, insert, 1)
# Remove the duplicate Rami L. HEALTHY_REVIEWS entry (the entire Downtown HEALTHY_REVIEWS block content).
dup = '''    "Downtown": [
        (2, "Rami L.", "Fries were cold and the order took forever. Staff apologised but the service needs work.",
         "We're sorry your fries arrived cold and the order took so long, Rami. That's not the experience we want for you — we've flagged it with the kitchen and would love to make it right on your next order.", "pending_approval"),
    ],'''
if dup in s:
    s = s.replace(dup, '    "Downtown": [],', 1)
    print("removed dup")
io.open(p, "w", encoding="utf-8").write(s)
print("done")
