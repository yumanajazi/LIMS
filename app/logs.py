"""SOP logbooks: one entry per annexure. To add or change a column, edit one line here
(or use the developer panel, which edits the stored definition without code).

Column text:  key|Label|type|extra      (a * after the type means required)
  d date      t text      x long text     n number (extra: min:max = SOP acceptance range)
  s choice (extra: A,B,C)  L link to a CHECKED entry of another logbook (extra: its key)
"""
WATER_POINTS = ",".join("RSH-W/SV-%03d" % i for i in range(1, 19))
OKNA = "Done,Not done,NA"
PF = "Pass,Fail"
AP = "Absent,Present,NA"


def _field(line):
    key, label, typ, *extra = line.split("|")
    req, typ, extra = typ.endswith("*"), typ.rstrip("*"), (extra[0] if extra else "")
    f = {"key": key, "label": label, "stage": "entry", "required": req,
         "type": {"d": "date", "t": "text", "x": "textarea", "n": "number", "s": "select", "L": "link"}[typ]}
    if typ == "d":
        f["default"] = "today"
        if any(w in label.lower() for w in ("expiry", "due", "release", "use before")):
            f.update(allow_future=True, default="")
    if typ == "s":
        f["options"] = extra.split(",")
        if "Fail" in f["options"]:
            f["fail_value"] = "Fail"
        if "Present" in f["options"]:
            f["fail_value"] = "Present"
    if typ == "L":
        f["link"] = extra
    if typ == "n" and extra:
        lo, hi = extra.split(":")
        f.update(min=float(lo), max=float(hi), spec=f"{lo} to {hi}")
    return f


def _log(key, sop, anx, title, cols, doc_no=None, extra=None):
    fields = [_field(c) for c in cols.strip().split("\n")]
    fields.append({"key": "remarks", "label": "Remarks / deviation (required if out of limit)", "type": "textarea", "stage": "entry"})
    fields.append({"key": "result", "label": "Status", "type": "text", "computed": True, "stage": "entry"})
    for f in fields:
        f.update((extra or {}).get(f["key"], {}))
    return {"key": key, "sop": sop, "title": title, "log": True, "unit_scoped": False,
            "doc_no": doc_no or f"RSH-W/QC-M/{sop:03d}/ANX/{anx:03d}/00",
            "stages": [
                {"key": "entry", "label": "Entry", "sign": "Done by", "evaluate": "result", "oos_note": "remarks",
                 "meaning": "I performed this activity and recorded it exactly as observed."},
                {"key": "check", "label": "Check", "sign": "Checked by", "distinct_from": ["entry"],
                 "meaning": "I have checked this entry."}],
            "fields": fields,
            "default_perms": {"analyst": ["view", "entry"], "microbiologist": ["view", "entry", "check"],
                              "qc_manager": ["view", "check"], "administrator": ["view"]}}


CLEAN5 = """date|Date|d*
time_from|Time from|t*
time_to|Time to|t*
door|Lab door|s*|""" + OKNA + """
handles|Door handles|s*|""" + OKNA + """
taps|Tap knobs|s*|""" + OKNA + """
bins|Waste bins|s*|""" + OKNA + """
bench|Work bench surface|s*|""" + OKNA
WEEK5 = "\n".join(l for l in CLEAN5.split("\n") if not l.startswith("time_"))
MEDIA_PREP = """date|Date|d*
media|Name of media|t*
receipt|Media receipt entry|L|media_receipt
maker|Manufacturer|t*
batch|Media batch no.|t*
expiry|Expiry date|d*
qty|Qty. prepared (ml)|n*
retained|Retained qty. in open box|t
ph_before|pH before sterilization|n
ph_after|pH after sterilization|n
autoclave|Autoclave cycle|L*|autoclave_use"""


def _incubator(prefix, sop, name):
    return [
        _log(f"{prefix}_temp", sop, 1, f"{name}: temperature", """date|Date|d*
equip|Equipment ID|t*
time|Time|t*
set_temp|Set temp. (°C)|n*
obs_temp|Observed temp. (°C)|n*"""),
        _log(f"{prefix}_daily", sop, 3, f"{name}: daily cleaning", """date|Date|d*
equip|Equipment ID|t*
time|Time of cleaning|t*
agent|Cleaning agent|t*"""),
        _log(f"{prefix}_weekly", sop, 4, f"{name}: weekly cleaning", """date|Date|d*
equip|Equipment ID|t*
start|Start time|t*
end|End time|t*
agent|Cleaning agent|t*"""),
        _log(f"{prefix}_use", sop, 5, f"{name}: usage", """equip|Equipment ID|t*
sample|Name of sample|t*
batch|Batch no.|t
set_temp|Set temp. (°C)|n*
date|Incubation start date|d*
start|Start time|t*
end_date|Release date|d*
end|End time|t*"""),
    ]


LOGS = [
    _log("authorised", 1, 3, "Authorised personnel", """name|Name|t*
designation|Designation|t
department|Department|t*"""),
    _log("visitor", 1, 4, "Visitor entry", """date|Date|d*
time_in|Time in|t*
name|Name of person|t*
dept|Designation / department|t
reason|Reason|t*
time_out|Time out|t*"""),
    _log("disinfectant", 2, 1, "Disinfectant preparation", """date|Preparation date|d*
name|Disinfectant|t*
conc|Concentration|t*
qty_taken|Qty. of disinfectant taken|t*
water|Qty. of water used|t*
total|Total qty. prepared|t*
use_before|Use before|d*"""),
    _log("clean_daily", 3, 1, "Lab cleaning: daily", CLEAN5 + "\ndisinfectant|Disinfectant lot|L|disinfectant"),
    _log("clean_weekly", 3, 2, "Lab cleaning: weekly", WEEK5 + "\ndisinfectant|Disinfectant lot|L|disinfectant"),
    _log("temp_rh", 4, 1, "Temperature & humidity", """date|Date|d*
shift|Shift / time window|t*
temp|Temp (°C)|n*|0:25
rh|RH (%)|n*|40:60"""),
    _log("balance_daily", 5, 1, "Balance: daily verification", """date|Date|d*
balance|Balance ID|t*
w1|1 g reading|n*|0.99:1.01
w50|50 g reading|n*|49.99:50.01
w200|200 g reading|n*|199.98:200.02
w500|500 g reading|n*|499.98:500.02
w1000|1000 g reading|n*|999.98:1000.02
w1200|1200 g reading|n*|1199.98:1200.02"""),
    _log("balance_monthly", 5, 2, "Balance: monthly calibration", """date|Date of calibration|d*
balance|Balance ID|t*
due|Calibration due on|d*
accuracy|Accuracy check|s*|""" + PF + """
eccentricity|Eccentricity (limit 0.02 g)|s*|""" + PF),
    _log("ph_cal", 6, 1, "pH meter: calibration", """date|Date|d*
instrument|Instrument ID|t*
buffer_date|Buffer preparation date|d*
ph4|Buffer 4.0 reading|n*|3.95:4.05
ph7|Buffer 7.0 reading|n*|6.95:7.05
ph92|Buffer 9.2 reading|n*|9.15:9.25"""),
    _log("ph_use", 6, 2, "pH meter: usage", """date|Date|d*
instrument|Instrument ID|t*
calibration|Calibration used|L*|ph_cal
sample|Sample name|t*
batch|Batch / lot|t
value|Result|t*
from|Time from|t*
to|Time to|t*"""),
    _log("media_receipt", 7, 1, "Media receipt", """date|Date of receiving|d*
media|Name of media|t*
batch|Batch no.|t*
expiry|Expiry date|d*
containers|Containers received|n*"""),
    _log("media_prep", 7, 3, "Media preparation & consumption", MEDIA_PREP),
    _log("media_stock", 7, 4, "Media stock", """receipt|Media receipt entry|L*|media_receipt
media|Name of media|t*
batch|Batch no.|t*
containers|Containers in stock|n*
opened|Date of opening|d
gpt|GPT entry|L|gpt"""),
    _log("sterility", 7, 5, "Media pre-incubation & sterility", """date|Date|d*
prep|Media preparation|L*|media_prep
incubated|Incubation start|d*
released|Release date|d*
observation|Growth observed|s*|Absent,Present"""),
    _log("autoclave_clean", 8, 1, "Double door autoclave: cleaning", """date|Date|d*
agent|Disinfectant used|t*
from|Time from|t*
to|Time to|t*"""),
    _log("autoclave_use", 8, 2, "Double door autoclave: usage", """date|Date|d*
load|Load description|t*
cycle|Sterilization cycle no.|t*
start|Cycle start time|t*
end|Cycle end time|t*
hold|Hold time|t*
set|Set temp. / pressure|t*
indicator|Steam indicator|s*|""" + PF),
    _log("gpt", 9, 1, "Growth promotion test", """date|Date of incubation|d*
prep|Media preparation|L*|media_prep
suspension|Culture suspension|L*|suspension
temp|Incubation temp.|t*
inoculated|cfu inoculated|n*
plate1|Plate 1 cfu|n*
plate2|Plate 2 cfu|n*
recovery|% recovery (50 to 200)|n*|50:200"""),
    _log("water_sampling", 10, 1, "Water sampling", """date|Date of sampling|d*
point|Sampling point|s*|""" + WATER_POINTS + """
location|Location|t*
water_type|Type of water|s*|Purified Water,Raw Water
time|Time|t*"""),
    _log("rm_sampling", 11, 1, "RM sampling & inward", """received|Date of receipt|d*
material|Raw material|t*
batch|Batch no.|t*
mfg|Mfg.|t*
exp|Exp.|t*
total|Total qty. received|t*
supplier|Supplier|t*
date|Date of sampling|d*
sampled_qty|Sampled qty.|t*"""),
    _log("water_analysis", 12, 1, "Water analysis (inward & result)", """sampling|Water sampling entry|L*|water_sampling
ar|A.R. No.|t*
date|Test date|d*
water_type|Type of water|s*|Purified Water,Raw Water
media|Media preparation used|L*|media_prep
tvc|TVC (cfu/ml; Purified NMT 100, Raw NMT 500)|t*
ecoli|E. coli|s|""" + AP + """
paeru|P. aeruginosa|s|""" + AP + """
saur|S. aureus|s|""" + AP + """
salm|Salmonella sp.|s|""" + AP + """
release|Release date|d*""", extra={"tvc": {"type": "count", "limit": 100,
                                    "limit_by": {"field": "water_type", "map": {"Purified Water": 100, "Raw Water": 500}}}}),
    _log("swab_request", 14, 1, "Swab sample request & cleaning check", """date|Sampling date|d*
equipment|Equipment name|t*
equip_id|Equipment ID / tag|t*
product|Previous product|t*
batch|Batch no.|t
cleaning|Type of cleaning|s*|Type A (Water rinse),Type B (Full detergent wash)
visual|Visually clean and dry|s*|Pass,Fail"""),
    _log("fumigant", 15, 2, "Fumigant preparation & consumption", """date|Date of preparation|d*
name|Fumigant solution|t*
volume|Volume of fumigant taken|t*
water|Volume of water|t*
total|Total qty. prepared|t*"""),
    _log("fumigation", 15, 1, "Fumigation", """date|Date|d*
area|Location / area|t*
solution|Fumigant solution used|L*|fumigant
start|Start time|t*
end|End time|t*"""),
    _log("env_mon", 16, 1, "Environmental monitoring", """date|Date of exposure|d*
completed|Date of completion|d*
area|Area / room|t*
point|Exposure point|t*
media|Media preparation used|L|media_prep
alert|Alert limit (CFU/4hr)|n*
action|Action limit (CFU/4hr)|n*
tbc|TBC (CFU/4hr)|t*
tfc|TFC (CFU/4hr)|t*""", extra={k: {"type": "count", "limit_field": "action"} for k in ("tbc", "tfc")}),
    _log("suspension", 17, 1, "Culture suspension preparation", """date|Date of preparation|d*
organism|Organism|t*
culture|Sub-culture used|L*|subculture
diluent|Diluent / media used|t*
concentration|Final concentration (cfu/ml)|t*
use_before|Use before|d*"""),
    _log("gram", 19, 1, "Gram staining", """date|Date|d*
sample|Organism / sample|t*
culture|Sub-culture entry|L|subculture
gram|Gram reaction|s*|Positive,Negative
morphology|Microscopic observation|t*"""),
    _log("vauto_clean", 20, 1, "Vertical autoclave: cleaning", """date|Date|d*
agent|Cleaning agent|t*
from|Time from|t*
to|Time to|t*"""),
    _log("vauto_use", 20, 2, "Vertical autoclave: cycle & usage", """date|Date|d*
load|Load description|t*
cycle|Cycle no.|t*
start|Start time|t*
end|End time|t*
set|Set temp. / pressure|t*
indicator|Steam indicator|s*|""" + PF),
    _log("glove_dab", 21, 1, "Personnel: glove finger dab", """date|Date|d*
person|Person monitored|t*
media|Media preparation used|L|media_prep
left|Left hand (cfu)|t*
right|Right hand (cfu)|t*
observation|Result|s*|""" + PF),
    _log("contact_plate", 21, 2, "Personnel: surface contact plate", """date|Date|d*
location|Location / surface|t*
media|Media preparation used|L|media_prep
count|Count (cfu)|t*
observation|Result|s*|""" + PF),
    *_incubator("laf", 22, "LAF"),
    _log("bsc_clean", 23, 1, "Biosafety cabinet: cleaning", """date|Date|d*
agent|Cleaning agent|t*
time|Time|t*"""),
    _log("bsc_uv", 23, 2, "Biosafety cabinet: UV light", """date|Date|d*
on|UV on time|t*
off|UV off time|t*"""),
    _log("bsc_use", 23, 3, "Biosafety cabinet: usage", """date|Date|d*
activity|Activity / sample|t*
from|Time from|t*
to|Time to|t*"""),
    *_incubator("binc", 24, "Bacteriological incubator"),
    *_incubator("bod", 25, "BOD incubator"),
    _log("cc_use", 26, 1, "Colony counter: usage", """date|Date|d*
time|Time|t*
media|Media type|t*
count|Counts (CFU)|t*"""),
    _log("cc_clean", 26, 2, "Colony counter: cleaning", """date|Date|d*
agent|Cleaning agent|t*
frequency|Frequency|s*|Daily,Weekly,Monthly"""),
    _log("cc_cal", 26, 3, "Colony counter: calibration", """date|Date|d*
due|Next due date|d*
reference|Standard reference|t*
observation|Observation|t*
compliance|Compliance|s*|""" + PF),
    _log("strain_receipt", 28, 1, "Microbial strain receipt", """date|Date of receiving|d*
strain|Name of strain|t*
atcc|ATCC / NCIM no.|t*
lot|Lot no.|t*
supplier|Supplier|t*"""),
    _log("subculture", 28, 4, "Strain sub-culturing", """strain|Strain receipt|L*|strain_receipt
organism|Organism|t*
lot|Lot no.|t*
date|Date of sub-culturing|d*
media|Media preparation used|L*|media_prep
incubated|Date of incubation|d*
release|Date of release|d*
previous|Previous passage no.|n*
passage|Current passage no.|n*"""),
    _log("purity", 28, 2, "Culture purity & characteristics", """date|Date of incubation|d*
culture|Sub-culture entry|L*|subculture
media|Media preparation used|L*|media_prep
colony|Colony characteristics|x*
gram|Gram staining entry|L|gram
biochemical|Biochemical response|t
observation|Purity|s*|""" + PF),
    _log("decon", 29, 1, "Decontamination cycle", """date|Date|d*
description|Description of load|t*
set|Set temp. and pressure|t*
start|Cycle start|t*
hold|Hold time|t*
end|Cycle end|t*"""),
    _log("waste", 29, 2, "Biomedical waste collection", """date|Date|d*
yellow|Yellow bag (kg)|n
red|Red bag (kg)|n
blue|Blue bag (kg)|n
collected|Date of collection|d*
time|Time|t*
by|Collected by|t*"""),
]
