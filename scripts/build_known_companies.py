"""Build corpus/known_companies.json: large SEC registrants outside the corpus.

Reads the cached SEC ticker file (ordered by size). The same ticker file and word
list give byte-identical output. The word list is the system's
/usr/share/dict/words by default, which differs between machines, so a rebuild
elsewhere can mark different names as ordinary words.

    python scripts/build_known_companies.py [--words /usr/share/dict/words]
"""

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--tickers", type=Path, default=ROOT / "data/raw/_meta/company_tickers.json")
parser.add_argument("--words", type=Path, default=Path("/usr/share/dict/words"),
                    help="English word list, used to spot names that are ordinary words")
parser.add_argument("--out", type=Path, default=ROOT / "corpus/known_companies.json")
args = parser.parse_args()
d = json.loads(args.tickers.read_text(encoding="utf-8"))
ours=set("AAPL MSFT NVDA AMZN JPM XOM WMT JNJ HD KO CAT DIS UNH VZ".split())
words = {w.strip() for w in args.words.read_text(encoding='utf-8').splitlines() if w[:1].islower()}
seen=set(); rows=[]
for e in d.values():
    if e['cik_str'] in seen: continue
    seen.add(e['cik_str']); rows.append(e)
rows=rows[:850]
SUF=r"(?:incorporated|inc|corporation|corp|company|companies|co|ltd|limited|plc|p\.l\.c|n\.v|nv|s\.a\.b\. de c\.v|sab de cv|s\.a|sa|s\.p\.a|spa|ag|se|asa|a/s|a s|l\.p|lp|llc|kgaa|group|holdings?|& co|and co|the|public ltd|sa/nv|adr)"
KEEP_UPPER=set("IBM AT&T UBS HSBC SAP BP RTX KKR CRH CSX EOG PPG PNC CVS TJX CME HCA KLA ASML MSCI ITT CDW NRG LPL TPG BHP RELX GSK NXP PG&E UDR NVR CBRE APA MKS RPM BCE HP US DT TE CNH DTE CMS SK GE".split())
def title(s):
    if s!=s.upper(): return s
    out=[]
    for i,w in enumerate(s.split()):
        if w in KEEP_UPPER: out.append(w)
        elif w.lower() in ('of','and','de') and i: out.append(w.lower())
        else: out.append('-'.join(p.capitalize() for p in w.split('-')))
    return ' '.join(out)
def stem(t):
    t=re.sub(r"\s*[/\\][A-Za-z]{0,4}(?:\s+[A-Za-z]{2,3})?[/\\]?\s*$","",t)
    t=re.sub(r"(?i)/adr/?|/new/?|/de/?|/cn$","",t)
    t=re.sub(r"\s*\(.*?\)\s*"," ",t).strip()
    while True:
        n=re.sub(rf"(?i)[\s,]+{SUF}\.?$","",t).rstrip(' ,&/')
        if n==t: break
        t=n
    t=re.sub(r"\.com$","",t)
    return title(re.sub(r"^The ","",t)).strip(' ,.')
# names people use that the registrant title does not give
EXTRA={"GOOGL":["Alphabet","Google","YouTube"],"META":["Meta","Meta Platforms","Facebook"],
 "TSLA":["Tesla"],"AVGO":["Broadcom"],"LLY":["Eli Lilly"],"V":["Visa"],"AMD":["AMD","Advanced Micro Devices"],
 "PG":["Procter & Gamble","P&G"],"INTC":["Intel"],"MCD":["McDonald's","McDonalds"],"C":["Citigroup","Citibank"],
 "IBM":["IBM","International Business Machines"],"BAC":["Bank of America"],"WFC":["Wells Fargo"],
 "GS":["Goldman Sachs"],"MS":["Morgan Stanley"],"BABA":["Alibaba"],"T":["AT&T"],"LOW":["Lowe's","Lowes"],
 "BMY":["Bristol Myers Squibb","Bristol-Myers Squibb"],"ORLY":["O'Reilly Automotive"],"TROW":["T. Rowe Price"],
 "DHI":["D.R. Horton"],"SCHW":["Charles Schwab"],"MCO":[],"BRK-B":["Berkshire Hathaway","Berkshire"],
 "TSM":["TSMC","Taiwan Semiconductor"],"COST":["Costco"],"PEP":["PepsiCo","Pepsi"],"SBUX":["Starbucks"],
 "CRM":["Salesforce"],"MDLZ":["Mondelez"],"F":["Ford","Ford Motor"],"GM":["General Motors"]}
# index, ratings and exchange names that filings mention in passing
SKIP={"MCO","NDAQ","MSCI","LSEGY","FICO"}
DISTINCT=set("Tesla Visa Oracle Intel Netflix Meta Broadcom Boeing Pfizer Chevron Cisco Merck Adobe Uber Nike Starbucks Ford Alphabet Berkshire Salesforce".split())
ORDINARY=set("Target Block Progressive Strategy Sea Unity Toast Gen Zoom Carrier Ball Crane Key Shell Carnival Waters Dover Fox Southern Dow Public Viking Equitable Reliance Discover Gap Root Everest Arch Flex Coherent Tempus Universal Teradyne Realty Travelers Williams Icon News".split())
NOT_TICKERS=set("LNG ESG ATM REIT ROE ROA NII AUM DOJ FTC EPA FDA USA API GPU CPU EDA APP PPL PEG SAP FICO MSCI ASX EPS DTE CDW PCG CCI ADR IOT VIK SIM PAC REG".split())
out=[]; names=set()
DESC=r"(?i)\s+(?:Systems|Technologies|Technology|Motor|Motors|Networks|Platforms|Pharmaceuticals|Laboratories|Sciences|Industries|Communications|Software|Automotive|US|Martin|Solutions|Holdings)$"
VAGUE=set("American United Advanced Applied General National International Texas Royal Analog Digital First Western Southern Pacific Global Universal Air Public Constellation Standard Liberty Summit Pinnacle Rocket Royalty Capital Modern Warner Charles Lincoln Martin Franklin Monster Simon Vertex Super Zoom Electric Energy".split())
DISTINCT|=set("Cisco Dell Micron Toyota Palantir T-Mobile Intel Gilead Lockheed Rivian".split())
def is_word(w):
    w=w.lower()
    return w in words or (w.endswith('s') and w[:-1] in words)
def names_for(t,e):
    base=EXTRA.get(t) or [stem(e['title'])]
    for n in list(base):
        short=re.sub(DESC,"",n)
        if short!=n and len(short)>=4 and ' ' not in short and short not in VAGUE: base=base+[short]
    return base
for e in rows:
    t=e['ticker']
    if t in ours or t in SKIP: continue
    for name in names_for(t,e):
        if len(name)<2 or name in names or re.search(r"(?i)\b(coca.cola|walmart|apple|amazon)\b",name): continue
        names.add(name)
        row={"name":name,"ticker":t}
        if name not in DISTINCT and (name in ORDINARY or (' ' not in name and name.lower() in words)): row["ordinary"]=True
        parts=name.split()
        if len(parts)>1 and all(is_word(w) or w in ('of','and','&') for w in parts): row["exact_case"]=True
        if t.lower() in words or t in NOT_TICKERS: row["ordinary_ticker"]=True
        out.append(row)
args.out.write_text('[\n' + ',\n'.join(json.dumps(r) for r in out) + '\n]\n', encoding='utf-8')
print(f"wrote {len(out)} names to {args.out}")
