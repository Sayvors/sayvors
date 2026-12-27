import io

p = r"D:\code\sayvors\apps\web\app\dashboard\page.tsx"
s = io.open(p, encoding="utf-8").read()

reps = [
    ("Edited after sync</span>", "{t.dashboard.attention.editedAfterSync}</span>"),
    (">See what changed →</Link>", ">{t.dashboard.attention.seeWhatChangedArrow}</Link>"),
    ("Review &amp; respond to all {editedTotal} <span aria-hidden> →</span>",
     "{t.dashboard.attention.reviewAndRespondAll(editedTotal)}"),
    ("Marked unavailable — no AI draft needed</span>", "{t.dashboard.attention.markedUnavailable}</span>"),
    ('title="Re-run the full AI pipeline on the new review text"', "title={t.dashboard.attention.rerunPipelineTitle}"),
]
for a, b in reps:
    n = s.count(a)
    print(n, a[:60])
    s = s.replace(a, b)
io.open(p, "w", encoding="utf-8").write(s)
print("done")
