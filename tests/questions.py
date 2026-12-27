"""The search, measured on the running stack: python3 tests/questions.py, after ./aeion up and ./aeion new demo

22 questions a person could ask about the pages of aeion-template, half of them in French while the pages are in English.
The page that answers must be among the first eight for 20 of them at least, and first for 15."""
import json
import sys
import time
from urllib.parse import quote
from urllib.request import urlopen

ADDRESS = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8700"
QUESTIONS = {
    "What must I read before editing a source file?": ["components/doc-gate"],
    "How do I move my project to the latest version of the template?": ["operations/template-update"],
    "Which hash algorithm should I use for a password?": ["policies/crypto"],
    "How do I stop someone pushing directly to main?": ["operations/github-protection"],
    "Is it safe to run code from a stranger's repository?": ["policies/untrusted-repositories"],
    "How should I write a line in the changelog?": ["policies/release-notes"],
    "When does a session hand over to the next one?": ["operations/context-safety"],
    "How are folders organized in a repository?": ["policies/repo-organization"],
    "Who can approve a change to a core rule?": ["components/spec-change", "components/spec-signoff"],
    "What are the five setups?": ["operations/setups"],
    "What should a screen look like on a phone?": ["policies/ui-ux"],
    "Comment lancer les tests en local ?": ["operations/build-and-test"],
    "Que faire si un secret a fuité ?": ["policies/security"],
    "Comment écrire un bon commentaire dans le code ?": ["policies/engineering"],
    "Quelles sont les trois boucles de travail ?": ["operations/loops"],
    "Comment démarrer un nouveau projet ?": ["operations/getting-started"],
    "Pourquoi le framework est-il facultatif ?": ["decisions/ADR-002-framework-optional"],
    "Comment éviter qu'une commande affiche un fichier énorme ?": ["policies/bounded-intake"],
    "Quelles compétences sont actives dans un profil ?": ["operations/skill-selection"],
    "Comment comparer les résultats des agents entre deux exécutions ?": ["operations/evals"],
    "Que préfère le propriétaire ?": ["policies/owner-preferences"],
    "Comment transformer les règles d'un dépôt en spécification ?": ["operations/write-an-axiomspec"],
}

PROMISE = 300  # Seconds. A new project is read within ten, then written page by page: a slow machine takes minutes.


def ask(path):
    with urlopen(f"{ADDRESS}/library/{path}", timeout=30) as answer:
        return json.load(answer)


def search(question):
    return list(dict.fromkeys(one["page"].partition("/library/page/")[2] for one in ask(f"search?limit=20&q={quote(question)}")["results"] if one["page"]))


def missing():
    """The pages of the demo that the search does not hold yet: each one there is found by its own description."""
    pages = {one["page"].partition("/library/page/")[2]: one["description"] for one in ask("list")["pages"] if one["description"]}
    demo = {page: said for page, said in pages.items() if page.startswith("demo/")}
    return [page for page, said in demo.items() if page not in search(said)] if "demo/knowledge/index.md" in demo else ["demo/knowledge/index.md"]


begin = time.monotonic()
while left := missing():
    if time.monotonic() - begin > PROMISE:
        sys.exit(f"The search does not hold {len(left)} pages of projects/demo, such as {left[0]}. Was it made? ./aeion new demo")
    time.sleep(2)
print(f"projects/demo is in the search, after {time.monotonic() - begin:.0f} s")
ranks, times = [], []
for question, pages in QUESTIONS.items():
    begin = time.monotonic()
    found = search(question)
    times.append(time.monotonic() - begin)
    ranks.append(next((place for place, page in enumerate(found[:8], 1) if page in [f"demo/knowledge/{name}.md" for name in pages]), 0))
    print(f"{ranks[-1] or '-':>2}  {question}")
first, three, right = (sum(0 < rank <= most for rank in ranks) for most in (1, 3, 8))
print(f"Of {len(ranks)}: {first} first, {three} among the first three, {right} among the first eight. {1000 * sorted(times)[len(times) // 2]:.0f} ms, at most {1000 * max(times):.0f}.")
sys.exit(right < 20 or first < 15)
