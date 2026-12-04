"""Lab settings and the built-in document-type definitions.

Everything lab-specific lives here or in the database (never scattered in the code):
units, roles, and the document types (JSON-like dicts). The Administrator can add more
document types from the web UI without touching code.
"""

UNITS = {
    "UNIT01": {"name": "Unit-01", "ar": "MU-I", "coa": "MUI",
               "title": "RSH Global Pvt. Ltd., Plot No.-3C, Industrial Area, Katha, Baddi-173205(H.P)"},
    "UNIT02": {"name": "Unit-02", "ar": "MU-II", "coa": "MUII",
               "title": "RSH Global Pvt. Ltd., Plot No.-74, DIC Industrial Area, Baddi-173205(H.P)"},
    # ASSUMPTION: the A.R. prefix for our own unit was not in the files. Change "ar" here when decided.
    "OWN": {"name": "Unit-03 (RSH Wellness)", "ar": "MU-W", "coa": "MUW",
            "title": "RSH Wellness Pvt. Ltd., Plot No.-2, HPSIDC Industrial Area, Baddi-173205 (H.P.)"},
}

ROLES = {"administrator": "Administrator", "microbiologist": "Microbiologist", "qc_manager": "QC Manager",
         "analyst": "Analyst", "unit": "Unit user"}
INTERNAL = {"administrator", "microbiologist", "qc_manager", "analyst"}   # see all units (if permitted)

SYSTEM_ACTIONS = [("audit", "View audit trail"), ("sops", "View SOP library")]
SYSTEM_DEFAULTS = {"audit": ["administrator", "qc_manager", "microbiologist"],
                   "sops": ["administrator", "microbiologist", "qc_manager", "analyst"]}

MLT_INWARD = {
    "key": "mlt_inward", "sop": 13, "icon": "🧫",
    "title": "Sample Inward & Microbial Analysis (MLT)",
    "doc_no": "RSH-W/QC-M/013/ANX/001-003/00",
    "unit_scoped": True, "ar": True, "unique": ["product", "batch_no", "sample_type"],
    "master_title": "Master Microbial Inward for {unit}",
    "stages": [
        {"key": "request", "label": "Sample request", "sign": "Requested by",
         "meaning": "I have submitted this sample for testing with the details recorded above."},
        {"key": "receive", "label": "Sample acceptance", "sign": "Accepted by", "issue_ar": True,
         "meaning": "I have accepted this sample in the condition recorded and issued the A.R. No."},
        {"key": "analysis", "label": "Analysis & results", "sign": "Test performed by",
         "evaluate": "test_result", "oos_note": "oos_note",
         "meaning": "I performed this analysis and the results are recorded exactly as observed."},
        {"key": "review", "label": "Review & release", "sign": "Test observed / checked by",
         "distinct_from": ["analysis"],
         "meaning": "I have reviewed these results against the raw data and release them."},
    ],
    "fields": [
        {"key": "product", "label": "Product name", "type": "text", "required": True, "stage": "request"},
        {"key": "sample_type", "label": "Sample type", "type": "select", "required": True, "stage": "request",
         "options": ["Finished Goods", "Raw Material", "Bulk", "In-process", "Other"]},
        {"key": "batch_no", "label": "Batch number", "type": "text", "required": True, "stage": "request"},
        {"key": "sku", "label": "SKU / Pack size", "type": "text", "required": True, "stage": "request"},
        {"key": "mfg", "label": "Mfg. (as written, e.g. 10/26)", "type": "text", "required": True, "stage": "request"},
        {"key": "exp", "label": "Exp. (as written, e.g. 12/29)", "type": "text", "required": True, "stage": "request"},
        {"key": "sample_sub_by", "label": "Sample submitted / sampled by", "type": "text", "required": True,
         "stage": "request"},
        {"key": "remarks", "label": "Remarks (if any)", "type": "textarea", "stage": "request"},

        {"key": "rec_date", "label": "Date of sample receiving", "type": "date", "required": True,
         "stage": "receive", "default": "today"},
        {"key": "rec_condition", "label": "Condition on receipt (label, quantity, container)", "type": "text",
         "required": True, "stage": "receive", "default": "Satisfactory"},

        {"key": "test_start", "label": "Test initiated date", "type": "date", "required": True,
         "stage": "analysis", "default": "today", "after": "rec_date"},
        {"key": "test_end", "label": "Test completion date", "type": "date", "required": True,
         "stage": "analysis", "after": "test_start"},
        {"key": "method", "label": "Test method used", "type": "text", "required": True, "stage": "analysis",
         "default": "RSH-W/QC-M/013/00"},
        {"key": "qty_used", "label": "Sample qty. used", "type": "text", "required": True, "stage": "analysis",
         "default": "10 g"},
        {"key": "tvc_p1", "label": "TBC plate 1 (number, <10, TNTC)", "type": "count", "stage": "analysis"},
        {"key": "tvc_p2", "label": "TBC plate 2 (number, <10, TNTC)", "type": "count", "stage": "analysis"},
        {"key": "tvc", "label": "TBC / TVC result (cfu/g or ml)", "type": "count", "required": True,
         "stage": "analysis", "limit": 100, "spec": "NMT 100 cfu/g or ml"},
        {"key": "ym_p1", "label": "TYMC plate 1 (number, <10, TNTC)", "type": "count", "stage": "analysis"},
        {"key": "ym_p2", "label": "TYMC plate 2 (number, <10, TNTC)", "type": "count", "stage": "analysis"},
        {"key": "ym", "label": "TYMC (Y&M) result (cfu/g or ml)", "type": "count", "required": True,
         "stage": "analysis", "limit": 10, "spec": "NMT 10 cfu/g or ml"},
        {"key": "path_ecoli", "label": "E. coli", "short": "E. coli", "type": "select", "stage": "analysis",
         "options": ["Absent", "Present", "NA"], "fail_value": "Present"},
        {"key": "path_paeru", "label": "P. aeruginosa", "short": "P. aeruginosa", "type": "select", "stage": "analysis",
         "options": ["Absent", "Present", "NA"], "fail_value": "Present"},
        {"key": "path_saur", "label": "S. aureus", "short": "S. aureus", "type": "select", "stage": "analysis",
         "options": ["Absent", "Present", "NA"], "fail_value": "Present"},
        {"key": "path_salm", "label": "Salmonella", "short": "Salmonella", "type": "select", "stage": "analysis",
         "options": ["Absent", "Present", "NA"], "fail_value": "Present"},
        {"key": "path_calb", "label": "C. albicans", "short": "C. albicans", "type": "select", "stage": "analysis",
         "options": ["Absent", "Present", "NA"], "fail_value": "Present"},
        {"key": "media_lot", "label": "Media preparation used", "type": "link", "link": "media_prep", "stage": "analysis"},
        {"key": "incubation", "label": "Incubator usage entry", "type": "link", "link": "binc_use", "stage": "analysis"},
        {"key": "oos_note", "label": "OOS note (required if any result is out of specification)",
         "type": "textarea", "stage": "analysis"},
        {"key": "test_result", "label": "Result vs specification", "type": "text", "computed": True,
         "stage": "analysis"},

        {"key": "release_date", "label": "Release date", "type": "date", "required": True,
         "stage": "review", "after": "test_end", "allow_future": True},
        {"key": "review_remark", "label": "Reviewer remark", "type": "textarea", "stage": "review"},
    ],
    "master": [
        {"label": "Sr No", "src": "sr_no", "stage": "receive"},
        {"label": "Rec. Date", "src": "f:rec_date", "stage": "receive"},
        {"label": "Sample Sub. By", "src": "f:sample_sub_by", "stage": "request"},
        {"label": "A.R. No.", "src": "ar_no", "stage": "receive"},
        {"label": "Product Name", "src": "f:product", "stage": "request"},
        {"label": "SKU", "src": "f:sku", "stage": "request"},
        {"label": "Batch No", "src": "f:batch_no", "stage": "request"},
        {"label": "MFG", "src": "f:mfg", "stage": "request"},
        {"label": "EXP", "src": "f:exp", "stage": "request"},
        {"label": "TVC", "src": "f:tvc", "stage": "analysis"},
        {"label": "Y&M", "src": "f:ym", "stage": "analysis"},
        {"label": "Pathogens", "src": "summary:path_ecoli,path_paeru,path_saur,path_salm,path_calb",
         "stage": "analysis"},
        {"label": "Analysis Date", "src": "f:test_start", "stage": "analysis"},
        {"label": "Release Date", "src": "f:release_date", "stage": "review"},
        {"label": "Done by", "src": "signer:analysis", "stage": "analysis"},
        {"label": "Test Result", "src": "f:test_result", "stage": "analysis"},
    ],
    # role -> what it may do on this document ("view" + stage keys). The Administrator edits this later.
    "default_perms": {
        "unit": ["view", "request"],
        "qc_manager": ["view"],
        "analyst": ["view", "analysis"],
        "microbiologist": ["view", "request", "receive", "review"],
        "administrator": ["view"],
    },
}

from .logs import LOGS

DOC_TYPES = [MLT_INWARD] + LOGS
