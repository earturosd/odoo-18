{
    "name": "Odock Lab Probe",
    "summary": "Minimal module used to validate real module builds in the Odock lab",
    "version": "18.0.2.0.0",
    "depends": ["base", "product"],
    "data": [
        "security/ir.model.access.csv",
        "data/probe_data.xml",
        "data/business_data.xml",
    ],
    "installable": True,
}
