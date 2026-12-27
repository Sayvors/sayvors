import io
p = r"D:\code\sayvors\deck\seed_healthy_demo.py"
s = io.open(p, encoding="utf-8").read()
needle = '            (2, "Rami L.", "Fries were cold and the order took forever. Staff apologised but the service needs work.",\n'
print("count", s.count(needle))
s = s.replace(needle, "", 1)
io.open(p, "w", encoding="utf-8").write(s)
print("done")
