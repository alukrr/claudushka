p='scripts/test_search_decision.py'
s=open(p,encoding='utf-8',newline='').read()
a='    ("Нужен поиск: курс евро сегодня", "курс евро сегодня"),\n'
assert s.count(a)==1; s=s.replace(a,'    ("Поиск нужен.\nНУЖЕН_ПОИСК: курс евро сегодня", "курс евро сегодня"),\n')
b='    "Поиск нужен\n",\n'
assert s.count(b)==1; s=s.replace(b,b+'    "Нужен поиск: курс евро сегодня",     # одна строка с объявлением решения — пояснение без запроса (как «Поиск нужен: …»)\n')
with open(p,'w',encoding='utf-8',newline='') as f: f.write(s)
