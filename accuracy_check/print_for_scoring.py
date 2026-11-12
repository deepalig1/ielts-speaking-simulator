import csv, json, re

cards = {c["id"]: c for c in json.load(open("data/task_cards.json"))["cards"]}
for a in csv.DictReader(open("accuracy_check/answers.csv")):
    c = cards[a["card_id"]]
    words = len(re.findall(r"[a-zA-Z]+(?:'[a-zA-Z]+)?", a["answer"]))
    print("=" * 70)
    print(f"{a['answer_id']}  |  {c['prompt']}  |  {words} words")
    for i, p in enumerate(c["points"], 1):
        print(f"  p{i}: {p['text']}")
    print()
    print(a["answer"])
    print()