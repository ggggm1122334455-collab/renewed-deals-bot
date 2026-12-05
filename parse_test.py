import re,html,sys
def txt(s): return re.sub(r"\s+"," ",html.unescape(re.sub(r"<[^>]+>"," ",re.sub(r"<(style|script)[^>]*>.*?</\1>"," ",s,flags=re.S))))
def parse_offers(p):
    out={"new":None,"used":None,"grade":None,"seller":None}
    m=re.search(r'id="newAccordionRow_0".{0,4000}?EGP\s*([\d,]+(?:\.\d+)?)',p,re.S)
    if m: out["new"]=float(m.group(1).replace(",",""))
    i=p.find('data-csa-c-slot-id="usedAccordionRow"')
    if i>=0:
        seg=p[i:i+14000]; t=txt(seg)
        g=re.search(r"Used\s*[–-]\s*(Like New|Very Good|Good|Acceptable)",t)
        pr=re.search(r"EGP\s*([\d,]+(?:\.\d+)?)",t)
        if g: out["grade"]=g.group(1)
        if pr: out["used"]=float(pr.group(1).replace(",",""))
        s=re.search(r"Sold by:?\s*([A-Za-z.][^|]{1,30}?)(?: FREE| Returns| Fulfilled| Ships|$)",t)
        out["seller"]= "Amazon Resale" if "Amazon Resale" in t else (s.group(1) if s else None)
    return out
if __name__=="__main__":
    p=open(sys.argv[1],encoding="utf8",errors="replace").read()
    o=parse_offers(p);print(o)
    if o["new"] and o["used"]: print("pct",round((1-o["used"]/o["new"])*100,1))
