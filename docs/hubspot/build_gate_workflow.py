"""Build the ICP fit gate workflow in a HubSpot portal, switched OFF.

Usage: HUBSPOT_TOKEN=... python3 build_gate_workflow.py [--dump] [--name "..."]
Needs the properties in icp-gate-higher-ed.md first. Each branch gets its own
action chain: HubSpot workflows are trees, two branches can't share a step.
The Custom agent action goes on the default branch, added in the UI.
"""
import json,os,sys,urllib.request,urllib.error
def call(m,p,b=None):
    r=urllib.request.Request("https://api.hubapi.com"+p,method=m,data=json.dumps(b).encode() if b is not None else None,headers={"content-type":"application/json","Authorization":"Bearer "+os.environ.get("HUBSPOT_TOKEN","x")})
    try:
        raw=urllib.request.urlopen(r,timeout=30).read()
        return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e: return {"_err":e.code,"_body":e.read().decode()[:1500]}

def f_enum(prop,op,vals): return {"property":prop,"operation":{"operator":op,"includeObjectsWithNoValueSet":False,"values":vals,"operationType":"ENUMERATION"},"filterType":"PROPERTY"}
def f_known(prop,op="IS_KNOWN"): return {"property":prop,"operation":{"operator":op,"includeObjectsWithNoValueSet":False,"operationType":"ALL_PROPERTY"},"filterType":"PROPERTY"}
def f_str(prop,op,vals): return {"property":prop,"operation":{"operator":op,"includeObjectsWithNoValueSet":False,"values":vals,"operationType":"MULTISTRING"},"filterType":"PROPERTY"}
def f_num(prop,op,v): return {"property":prop,"operation":{"operator":op,"includeObjectsWithNoValueSet":False,"value":v,"operationType":"NUMBER"},"filterType":"PROPERTY"}
def AND(*filters,branches=()): return {"filterBranches":list(branches),"filters":list(filters),"filterBranchType":"AND","filterBranchOperator":"AND"}
def company(*filters): return {"filterBranches":[],"filters":list(filters),"objectTypeId":"0-2","operator":"IN_LIST","associationTypeId":1,"associationCategory":"HUBSPOT_DEFINED","filterBranchType":"ASSOCIATION","filterBranchOperator":"AND"}
def OR(*ands): return {"filterBranches":list(ands),"filters":[],"filterBranchType":"OR","filterBranchOperator":"OR"}
def setp(aid,prop,val,nxt=None):
    a={"actionId":aid,"actionTypeVersion":0,"actionTypeId":"0-5","fields":{"property_name":prop,"value":{"staticValue":val,"type":"STATIC_VALUE"}},"type":"SINGLE_CONNECTION"}
    if nxt: a["connection"]={"edgeType":"STANDARD","nextActionId":nxt}
    return a
def br(name,fb,nxt): return {"filterBranch":fb,"branchName":name,"connection":{"edgeType":"STANDARD","nextActionId":nxt}}

FREE=["@gmail.com","@yahoo.com","@hotmail.com","@outlook.com","@aol.com","@icloud.com","@proton.me","@mailinator.com","@10minutemail.com","@guerrillamail.com"]
US=["United States","US","USA"]
fail_rules=OR(
  AND(f_enum("contact_entity_type","IS_ANY_OF",["student","vendor","competitor","personal"])),
  AND(branches=[company(f_enum("institution_type","IS_ANY_OF",["2_year","for_profit","not_higher_ed"]))]),
  AND(branches=[company(f_num("annualrevenue","IS_LESS_THAN",25000000))]),
  AND(f_known("country"), f_str("country","IS_NOT_EQUAL_TO",US)),
)
pass_rules=OR(AND(
  f_enum("contact_entity_type","IS_ANY_OF",["higher_ed"]),
  f_str("country","IS_EQUAL_TO",US),
  branches=[company(f_enum("institution_type","IS_ANY_OF",["4_year_public","4_year_private_nonprofit"]),
                    f_num("annualrevenue","IS_GREATER_THAN_OR_EQUAL_TO",25000000))]))

branches=[
 ("Company already pass", OR(AND(branches=[company(f_enum("icp_fit_result","IS_ANY_OF",["pass"]))])), "pass", "Copied from company ICP flag"),
 ("Company already fail", OR(AND(branches=[company(f_enum("icp_fit_result","IS_ANY_OF",["fail"]))])), "fail", "Copied from company ICP flag"),
 ("Free, disposable or spam email", OR(AND(f_str("email","CONTAINS",FREE))), "fail", "Free, disposable or spam email"),
 ("Fails a rule", fail_rules, "fail", "Fails a fit rule: entity type, institution type, revenue under $25M, or outside US"),
 ("Passes every rule", pass_rules, "pass", "Higher Ed, 4-year nonprofit or public, revenue $25M+, US"),
]
actions=[{"actionId":"1","type":"LIST_BRANCH","listBranches":[],"defaultBranch":{"edgeType":"STANDARD","nextActionId":"100"}}]
def chain(start, result, reason, source, conf):
    ids=[str(start+i) for i in range(4)]
    return [setp(ids[0],"icp_fit_result",result,ids[1]), setp(ids[1],"icp_fit_source",source,ids[2]),
            setp(ids[2],"icp_confidence",conf,ids[3]), setp(ids[3],"icp_fit_reason",reason)]
for i,(name,fb,res,reason) in enumerate(branches):
    start=10*(i+1)
    actions[0]["listBranches"].append(br(name,fb,str(start)))
    actions+=chain(start,res,reason,"rules","high")
actions+=chain(100,"unknown","Rules could not decide. Agent step goes here.","rules","low")
flow={"type":"CONTACT_FLOW","objectTypeId":"0-1","flowType":"WORKFLOW","isEnabled":False,
 "name":(sys.argv[sys.argv.index("--name")+1] if "--name" in sys.argv else "[ICP] Fit Gate"),
 "description":"Higher ed ICP fit gate. Built OFF. Rules branches only; add the Custom agent action on the default branch in the UI.",
 "startActionId":"1","nextAvailableActionId":"110","actions":actions,
 "enrollmentCriteria":{"shouldReEnroll":False,"type":"LIST_BASED","unEnrollObjectsNotMeetingCriteria":False,"reEnrollmentTriggersFilterBranches":[],
  "listFilterBranch":OR(AND(f_known("icp_fit_result","IS_UNKNOWN"), f_enum("lifecyclestage","IS_NONE_OF",["customer"]), f_known("email")))},
 "timeWindows":[],"blockedDates":[],"customProperties":{},"dataSources":[],"suppressionListIds":[],"canEnrollFromSalesforce":False}
if "--dump" in sys.argv: print(json.dumps(flow,indent=1)); sys.exit()
r=call("POST","/automation/v4/flows",flow)
print(json.dumps({k:r.get(k) for k in ("id","name","isEnabled","_err","_body")},indent=1))
