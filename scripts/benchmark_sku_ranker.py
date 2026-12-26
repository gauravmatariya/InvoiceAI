"""Reproducible held-out SKU benchmark: Exact vs Fuzzy (difflib) vs CharNgramTfIdfRanker.

Run:
    python scripts/benchmark_sku_ranker.py
"""

from __future__ import annotations

import difflib
import json
import os
import platform
import sys
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.extraction.sku_ranker import CharNgramTfIdfRanker  # noqa: E402
from backend.app.extraction.validators import normalize_sku  # noqa: E402

REPORT_PATH = ROOT_DIR / "fixtures" / "sku_benchmark_report.json"


def _po(
    line_id: str,
    sku: str,
    desc: str,
    unit: str,
    attrs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": line_id,
        "sku_norm": sku,
        "description": desc,
        "unit_norm": unit,
        "attributes_json": attrs or {},
    }


def _q(
    qid: str,
    cat: str,
    sku: str,
    desc: str,
    unit: str,
    expected_id: str,
    hard_neg_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": qid,
        "category": cat,
        "query_sku": sku,
        "query_desc": desc,
        "query_unit": unit,
        "expected_id": expected_id,
        "hard_negative_ids": hard_neg_ids or [],
    }


def build_po_catalog() -> list[dict[str, Any]]:
    """Build deterministic realistic industrial B2B PO line catalog with hard-negative pairs."""
    return [
        # Fasteners - Bolts M8 / M10 / M12 in SS304 / SS316 / MS
        _po(
            "po_bolt_m8_304",
            "SS-BOLT-M8-304",
            "Hex Bolt M8x30 SS 304",
            "PCS",
            {"thread": "M8", "grade": "304"},
        ),
        _po(
            "po_bolt_m8_316",
            "SS-BOLT-M8-316",
            "Hex Bolt M8x30 SS 316",
            "PCS",
            {"thread": "M8", "grade": "316"},
        ),
        _po(
            "po_bolt_m10_304",
            "FAST-M10-304",
            "Hex Bolt M10x40 SS 304",
            "PCS",
            {"thread": "M10", "grade": "304"},
        ),
        _po(
            "po_bolt_m10_316",
            "FAST-M10-316",
            "Hex Bolt M10x40 SS 316",
            "PCS",
            {"thread": "M10", "grade": "316"},
        ),
        _po(
            "po_bolt_m12_40_88",
            "MS-BOLT-M12X40-88",
            "High Tensile Hex Bolt M12x40 Class 8.8",
            "PCS",
        ),
        _po(
            "po_bolt_m12_60_88",
            "MS-BOLT-M12X60-88",
            "High Tensile Hex Bolt M12x60 Class 8.8",
            "PCS",
        ),
        _po(
            "po_bolt_m12_40_109",
            "MS-BOLT-M12X40-109",
            "High Tensile Hex Bolt M12x40 Class 10.9",
            "PCS",
        ),
        # Nuts
        _po("po_nut_m8_304", "SS-NUT-M8-304", "Lock Nut M8 SS 304", "PCS"),
        _po("po_nut_m10_304", "SS-NUT-M10-304", "Lock Nut M10 SS 304", "PCS"),
        _po("po_nut_m10_316", "SS-NUT-M10-316", "Lock Nut M10 SS 316", "PCS"),
        # Washers (PCS vs BOX variants)
        _po("po_washer_8mm_pcs", "SS-WASHER-8MM", "Flat Washer 8mm SS 304", "PCS"),
        _po("po_washer_10mm_pcs", "SS-WASHER-10MM", "Flat Washer 10mm SS 304", "PCS"),
        _po("po_washer_10mm_316", "SS-WASHER-10MM-316", "Flat Washer 10mm SS 316", "PCS"),
        _po(
            "po_washer_10mm_box",
            "SS-WASHER-10MM-BX",
            "Flat Washer 10mm SS 304 Pack of 100",
            "BOX",
        ),
        # Anchors & Lugs (8mm vs 10mm vs 16mm)
        _po("po_anchor_8mm", "BF-ANCHOR-8MM", "Anchor Fastener 8mm Carbon Steel", "PCS"),
        _po("po_anchor_10mm", "BF-ANCHOR-10MM", "Anchor Fastener 10mm Carbon Steel", "PCS"),
        _po(
            "po_anchor_10mm_box",
            "BF-ANCHOR-10MM-BOX",
            "Anchor Fastener 10mm Carbon Steel Box",
            "BOX",
        ),
        _po("po_lug_10mm", "KI-LUG-10MM", "Copper Cable Lug 10mm Heavy Duty", "PCS"),
        _po("po_lug_16mm", "KI-LUG-16MM", "Copper Cable Lug 16mm Heavy Duty", "PCS"),
        # Valves (15mm vs 25mm vs 32mm; Brass vs SS)
        _po("po_valve_15mm_brass", "BRASS-VALVE-15MM", "Forged Brass Ball Valve 15mm", "PCS"),
        _po("po_valve_25mm_brass", "BRASS-VALVE-25MM", "Forged Brass Ball Valve 25mm", "PCS"),
        _po("po_valve_32mm_brass", "BRASS-VALVE-32MM", "Forged Brass Ball Valve 32mm", "PCS"),
        _po("po_valve_25mm_ss304", "SS-VALVE-25MM-304", "Stainless Ball Valve 25mm SS 304", "PCS"),
        _po("po_valve_25mm_ss316", "SS-VALVE-25MM-316", "Stainless Ball Valve 25mm SS 316", "PCS"),
        _po(
            "po_valve_25mm_ctn",
            "BRASS-VALVE-25MM-CTN",
            "Forged Brass Ball Valve 25mm Carton",
            "CTN",
        ),
        # Seals & Gaskets
        _po("po_seal_40mm_nbr", "SEAL-NIT-40", "Nitrile Oil Seal 40mm", "PCS"),
        _po("po_seal_50mm_nbr", "SEAL-NIT-50", "Nitrile Oil Seal 50mm", "PCS"),
        _po("po_seal_40mm_fkm", "SEAL-VITON-40", "Viton FKM Oil Seal 40mm", "PCS"),
        _po("po_gasket_25mm_ptfe", "GSK-PTFE-25MM", "PTFE Flange Gasket 25mm", "PCS"),
        _po("po_gasket_40mm_ptfe", "GSK-PTFE-40MM", "PTFE Flange Gasket 40mm", "PCS"),
        # Tapes & Tubes (ROLL vs PKT vs MTR)
        _po("po_ptfe_tape_12mm_roll", "PTFE-TAPE-12MM", "PTFE Thread Seal Tape 12mm", "ROLL"),
        _po(
            "po_ptfe_tape_12mm_pkt",
            "PTFE-TAPE-12MM-PKT",
            "PTFE Thread Seal Tape 12mm Pack",
            "PKT",
        ),
        _po("po_tube_8mm_mtr", "PU-TUBE-8MM", "Pneumatic PU Tube 8mm Blue", "MTR"),
        _po("po_tube_10mm_mtr", "PU-TUBE-10MM", "Pneumatic PU Tube 10mm Blue", "MTR"),
        _po("po_tube_8mm_roll", "PU-TUBE-8MM-ROLL", "Pneumatic PU Tube 8mm Blue 100m", "ROLL"),
        # Bearings & Fittings
        _po("po_bearing_6204", "BRG-6204-2RS", "Deep Groove Ball Bearing 6204 2RS", "PCS"),
        _po("po_bearing_6205", "BRG-6205-2RS", "Deep Groove Ball Bearing 6205 2RS", "PCS"),
        _po("po_elbow_8mm_brass", "BRASS-ELB-8MM", "Brass Compression Elbow 8mm", "PCS"),
        _po("po_elbow_10mm_brass", "BRASS-ELB-10MM", "Brass Compression Elbow 10mm", "PCS"),
        _po(
            "po_clamp_25mm_304",
            "HOSE-CLAMP-25MM-304",
            "Worm Drive Hose Clamp 25mm SS 304",
            "PCS",
        ),
        _po(
            "po_clamp_25mm_316",
            "HOSE-CLAMP-25MM-316",
            "Worm Drive Hose Clamp 25mm SS 316",
            "PCS",
        ),
        _po(
            "po_clamp_25mm_box",
            "HOSE-CLAMP-25MM-BOX",
            "Worm Drive Hose Clamp 25mm SS 304 Box",
            "BOX",
        ),
    ]


def build_heldout_queries() -> list[dict[str, Any]]:
    """Create 72 held-out benchmark queries across 6 realistic B2B reconciliation categories."""
    specs: list[tuple[Any, ...]] = [
        # 1. Exact & separator/unit-synonym variants (12)
        (
            "Q01",
            "exact_punctuation",
            "SS-BOLT-M8-304",
            "Hex Bolt M8x30 SS 304",
            "PCS",
            "po_bolt_m8_304",
        ),
        (
            "Q02",
            "exact_punctuation",
            "BRASS-VALVE-25MM",
            "Forged Brass Ball Valve 25mm",
            "PCS",
            "po_valve_25mm_brass",
        ),
        (
            "Q03",
            "exact_punctuation",
            "SEAL-NIT-40",
            "Nitrile Oil Seal 40mm",
            "PCS",
            "po_seal_40mm_nbr",
        ),
        (
            "Q04",
            "exact_punctuation",
            "BRG-6204-2RS",
            "Deep Groove Ball Bearing 6204 2RS",
            "PCS",
            "po_bearing_6204",
        ),
        (
            "Q05",
            "exact_punctuation",
            "FAST-M10-304",
            "Hex Bolt M10x40 SS 304",
            "PCS",
            "po_bolt_m10_304",
        ),
        (
            "Q06",
            "exact_punctuation",
            "GSK-PTFE-25MM",
            "PTFE Flange Gasket 25mm",
            "PCS",
            "po_gasket_25mm_ptfe",
        ),
        (
            "Q07",
            "exact_punctuation",
            "SS/BOLT/M8/304",
            "Hex Bolt M8x30 SS304",
            "NOS",
            "po_bolt_m8_304",
        ),
        (
            "Q08",
            "exact_punctuation",
            "BRASS VALVE 25MM",
            "Forged Brass Ball Valve 25mm",
            "PIECES",
            "po_valve_25mm_brass",
        ),
        (
            "Q09",
            "exact_punctuation",
            "SEAL.NIT.40",
            "Nitrile Oil Seal 40mm",
            "EA",
            "po_seal_40mm_nbr",
        ),
        (
            "Q10",
            "exact_punctuation",
            "SS NUT M10 316",
            "Lock Nut M10 SS 316",
            "UNIT",
            "po_nut_m10_316",
        ),
        ("Q11", "exact_punctuation", "KI LUG 10MM", "Copper Cable Lug 10mm", "NOS", "po_lug_10mm"),
        (
            "Q12",
            "exact_punctuation",
            "PU.TUBE.8MM",
            "Pneumatic PU Tube 8mm Blue",
            "M",
            "po_tube_8mm_mtr",
        ),
        # 2. OCR Character Noise (12)
        ("Q13", "ocr_noise", "SEAL-N1T-40", "Nitr1le 0il Seal 40mm", "PCS", "po_seal_40mm_nbr"),
        (
            "Q14",
            "ocr_noise",
            "SS-8OLT-M8-3O4",
            "Hex B0lt M8x30 SS 304",
            "PCS",
            "po_bolt_m8_304",
            ["po_bolt_m8_316"],
        ),
        (
            "Q15",
            "ocr_noise",
            "BRAS-VALVE-25MM",
            "Forged Bras Ba11 Valve 25mm",
            "PCS",
            "po_valve_25mm_brass",
        ),
        (
            "Q16",
            "ocr_noise",
            "FA5T-M10-3O4",
            "Hex BoIt M10x40 SS 304",
            "PCS",
            "po_bolt_m10_304",
            ["po_bolt_m10_316"],
        ),
        (
            "Q17",
            "ocr_noise",
            "SS-WASHER-10MN",
            "F1at Wa5her 10mm SS 304",
            "PCS",
            "po_washer_10mm_pcs",
            ["po_washer_8mm_pcs", "po_washer_10mm_316", "po_washer_10mm_box"],
        ),
        (
            "Q18",
            "ocr_noise",
            "BF-ANCH0R-8MM",
            "Anch0r Fa5tener 8mm Carbon Stee1",
            "PCS",
            "po_anchor_8mm",
            ["po_anchor_10mm"],
        ),
        (
            "Q19",
            "ocr_noise",
            "KI-LVG-16MM",
            "C0pper Cab1e Lug 16mm Heavy Duty",
            "PCS",
            "po_lug_16mm",
            ["po_lug_10mm"],
        ),
        (
            "Q20",
            "ocr_noise",
            "GSK-PTFE-4OMM",
            "PTFE F1ange Ga5ket 40mm",
            "PCS",
            "po_gasket_40mm_ptfe",
            ["po_gasket_25mm_ptfe"],
        ),
        (
            "Q21",
            "ocr_noise",
            "PTFE-TAPE-12MN",
            "PTFE Thread Sea1 Tape 12mm",
            "ROLL",
            "po_ptfe_tape_12mm_roll",
            ["po_ptfe_tape_12mm_pkt"],
        ),
        (
            "Q22",
            "ocr_noise",
            "BRG-6205-2R5",
            "Deep Gr0ove Ba11 Bearing 6205 2RS",
            "PCS",
            "po_bearing_6205",
            ["po_bearing_6204"],
        ),
        (
            "Q23",
            "ocr_noise",
            "BRASS-EL8-10MM",
            "Bras5 Compre5sion E1bow 10mm",
            "PCS",
            "po_elbow_10mm_brass",
            ["po_elbow_8mm_brass"],
        ),
        (
            "Q24",
            "ocr_noise",
            "MS-8OLT-M12X60-88",
            "High Tensi1e Hex B0lt M12x60 Class 8.8",
            "PCS",
            "po_bolt_m12_60_88",
            ["po_bolt_m12_40_88", "po_bolt_m12_40_109"],
        ),
        # 3. Supplier Prefix Aliases & Reordered Vendor Descriptions (14)
        (
            "Q25",
            "supplier_alias",
            "VND-HEX-M10-SS",
            "AISI 304 Stainless Hex Bolt M10x40",
            "PCS",
            "po_bolt_m10_304",
            ["po_bolt_m10_316", "po_bolt_m8_304"],
        ),
        (
            "Q26",
            "supplier_alias",
            "APF-HXBLT-M8-A2",
            "Grade 304 Stainless Hex Bolt M8x30",
            "PCS",
            "po_bolt_m8_304",
            ["po_bolt_m8_316", "po_bolt_m10_304"],
        ),
        (
            "Q27",
            "supplier_alias",
            "MFC-BALLV-25",
            "Ball Valve 25mm Forged Brass",
            "PCS",
            "po_valve_25mm_brass",
            ["po_valve_15mm_brass", "po_valve_32mm_brass", "po_valve_25mm_ctn"],
        ),
        (
            "Q28",
            "supplier_alias",
            "MFC-BV-15-BR",
            "15mm Ball Valve Forged Brass",
            "PCS",
            "po_valve_15mm_brass",
            ["po_valve_25mm_brass"],
        ),
        (
            "Q29",
            "supplier_alias",
            "DEC-SEAL-NBR40",
            "40mm Oil Seal Nitrile NBR",
            "PCS",
            "po_seal_40mm_nbr",
            ["po_seal_50mm_nbr", "po_seal_40mm_fkm"],
        ),
        (
            "Q30",
            "supplier_alias",
            "KIS-CU-LUG-10",
            "10mm Heavy Duty Cable Lug Copper",
            "PCS",
            "po_lug_10mm",
            ["po_lug_16mm"],
        ),
        (
            "Q31",
            "supplier_alias",
            "BHF-ANC-8-CS",
            "8mm Carbon Steel Anchor Fastener",
            "PCS",
            "po_anchor_8mm",
            ["po_anchor_10mm"],
        ),
        (
            "Q32",
            "supplier_alias",
            "SKF-IND-6204RS",
            "Ball Bearing 6204 2RS Deep Groove",
            "PCS",
            "po_bearing_6204",
            ["po_bearing_6205"],
        ),
        (
            "Q33",
            "supplier_alias",
            "SUP-PTFE-GSK25",
            "25mm Flange Gasket PTFE",
            "PCS",
            "po_gasket_25mm_ptfe",
            ["po_gasket_40mm_ptfe"],
        ),
        (
            "Q34",
            "supplier_alias",
            "VND-WSH-10-A4",
            "10mm SS 316 Washer Flat",
            "PCS",
            "po_washer_10mm_316",
            ["po_washer_10mm_pcs", "po_washer_10mm_box"],
        ),
        (
            "Q35",
            "supplier_alias",
            "PNU-BLUE-8",
            "Blue Pneumatic PU Tube 8mm",
            "MTR",
            "po_tube_8mm_mtr",
            ["po_tube_10mm_mtr", "po_tube_8mm_roll"],
        ),
        (
            "Q36",
            "supplier_alias",
            "CLM-WD-25-SS316",
            "25mm SS 316 Hose Clamp Worm Drive",
            "PCS",
            "po_clamp_25mm_316",
            ["po_clamp_25mm_304"],
        ),
        (
            "Q37",
            "supplier_alias",
            "VND-ELBOW-8BR",
            "8mm Compression Elbow Brass",
            "PCS",
            "po_elbow_8mm_brass",
            ["po_elbow_10mm_brass"],
        ),
        (
            "Q38",
            "supplier_alias",
            "HT-BOLT-12-40-109",
            "Class 10.9 High Tensile Bolt M12x40",
            "PCS",
            "po_bolt_m12_40_109",
            ["po_bolt_m12_40_88", "po_bolt_m12_60_88"],
        ),
        # 4. Dimension Hard Negatives (12)
        (
            "Q39",
            "dimension_hard_negative",
            "IND-WASH-8",
            "SS304 Washer Flat 8mm",
            "PCS",
            "po_washer_8mm_pcs",
            ["po_washer_10mm_pcs"],
        ),
        (
            "Q40",
            "dimension_hard_negative",
            "IND-WASH-10",
            "SS304 Washer Flat 10mm",
            "PCS",
            "po_washer_10mm_pcs",
            ["po_washer_8mm_pcs"],
        ),
        (
            "Q41",
            "dimension_hard_negative",
            "SUP-ANC-8",
            "8mm Fastener Anchor Carbon Steel",
            "PCS",
            "po_anchor_8mm",
            ["po_anchor_10mm"],
        ),
        (
            "Q42",
            "dimension_hard_negative",
            "SUP-ANC-10",
            "10mm Fastener Anchor Carbon Steel",
            "PCS",
            "po_anchor_10mm",
            ["po_anchor_8mm"],
        ),
        (
            "Q43",
            "dimension_hard_negative",
            "VND-NUT-M8-SS",
            "SS304 M8 Lock Nut",
            "PCS",
            "po_nut_m8_304",
            ["po_nut_m10_304"],
        ),
        (
            "Q44",
            "dimension_hard_negative",
            "VND-NUT-M10-SS",
            "SS304 M10 Lock Nut",
            "PCS",
            "po_nut_m10_304",
            ["po_nut_m8_304", "po_nut_m10_316"],
        ),
        (
            "Q45",
            "dimension_hard_negative",
            "BR-VALVE-32",
            "32mm Ball Valve Forged Brass",
            "PCS",
            "po_valve_32mm_brass",
            ["po_valve_25mm_brass", "po_valve_15mm_brass"],
        ),
        (
            "Q46",
            "dimension_hard_negative",
            "SUP-LUG-16",
            "16mm Cable Lug Copper Heavy Duty",
            "PCS",
            "po_lug_16mm",
            ["po_lug_10mm"],
        ),
        (
            "Q47",
            "dimension_hard_negative",
            "NBR-SEAL-50",
            "50mm Nitrile Oil Seal",
            "PCS",
            "po_seal_50mm_nbr",
            ["po_seal_40mm_nbr"],
        ),
        (
            "Q48",
            "dimension_hard_negative",
            "PTFE-GASK-40",
            "40mm Gasket Flange PTFE",
            "PCS",
            "po_gasket_40mm_ptfe",
            ["po_gasket_25mm_ptfe"],
        ),
        (
            "Q49",
            "dimension_hard_negative",
            "PU-10MM-BLUE",
            "10mm Blue PU Tube Pneumatic",
            "MTR",
            "po_tube_10mm_mtr",
            ["po_tube_8mm_mtr"],
        ),
        (
            "Q50",
            "dimension_hard_negative",
            "HT-BOLT-M12X60",
            "Class 8.8 Hex Bolt M12x60 High Tensile",
            "PCS",
            "po_bolt_m12_60_88",
            ["po_bolt_m12_40_88"],
        ),
        # 5. Material & Grade Hard Negatives (12)
        (
            "Q51",
            "grade_hard_negative",
            "VND-BOLT-M8-304",
            "AISI 304 Stainless Bolt Hex M8x30",
            "PCS",
            "po_bolt_m8_304",
            ["po_bolt_m8_316"],
        ),
        (
            "Q52",
            "grade_hard_negative",
            "VND-BOLT-M8-316",
            "AISI 316 Stainless Bolt Hex M8x30",
            "PCS",
            "po_bolt_m8_316",
            ["po_bolt_m8_304"],
        ),
        (
            "Q53",
            "grade_hard_negative",
            "VND-BOLT-M10-316",
            "AISI 316 Stainless Bolt Hex M10x40",
            "PCS",
            "po_bolt_m10_316",
            ["po_bolt_m10_304"],
        ),
        (
            "Q54",
            "grade_hard_negative",
            "VND-NUT-M10-316",
            "SS316 M10 Lock Nut",
            "PCS",
            "po_nut_m10_316",
            ["po_nut_m10_304"],
        ),
        (
            "Q55",
            "grade_hard_negative",
            "VND-NUT-M10-304",
            "SS304 M10 Lock Nut",
            "PCS",
            "po_nut_m10_304",
            ["po_nut_m10_316"],
        ),
        (
            "Q56",
            "grade_hard_negative",
            "SUP-VALVE-25-304",
            "SS304 Ball Valve 25mm",
            "PCS",
            "po_valve_25mm_ss304",
            ["po_valve_25mm_ss316", "po_valve_25mm_brass"],
        ),
        (
            "Q57",
            "grade_hard_negative",
            "SUP-VALVE-25-316",
            "SS316 Ball Valve 25mm",
            "PCS",
            "po_valve_25mm_ss316",
            ["po_valve_25mm_ss304", "po_valve_25mm_brass"],
        ),
        (
            "Q58",
            "grade_hard_negative",
            "VND-CLAMP-25-304",
            "SS304 25mm Hose Clamp",
            "PCS",
            "po_clamp_25mm_304",
            ["po_clamp_25mm_316"],
        ),
        (
            "Q59",
            "grade_hard_negative",
            "VND-CLAMP-25-316",
            "SS316 25mm Hose Clamp",
            "PCS",
            "po_clamp_25mm_316",
            ["po_clamp_25mm_304"],
        ),
        (
            "Q60",
            "grade_hard_negative",
            "SUP-HTB-12X40-88",
            "Grade 8.8 Bolt M12x40",
            "PCS",
            "po_bolt_m12_40_88",
            ["po_bolt_m12_40_109"],
        ),
        (
            "Q61",
            "grade_hard_negative",
            "SUP-HTB-12X40-109",
            "Grade 10.9 Bolt M12x40",
            "PCS",
            "po_bolt_m12_40_109",
            ["po_bolt_m12_40_88"],
        ),
        (
            "Q62",
            "grade_hard_negative",
            "VND-SEAL-40-FKM",
            "40mm FKM Viton Seal",
            "PCS",
            "po_seal_40mm_fkm",
            ["po_seal_40mm_nbr"],
        ),
        # 6. Unit / Pack Compatibility Hard Negatives (10)
        (
            "Q63",
            "unit_hard_negative",
            "VND-WASHER-10-PACK",
            "Flat Washer 10mm SS 304",
            "BOX",
            "po_washer_10mm_box",
            ["po_washer_10mm_pcs"],
        ),
        (
            "Q64",
            "unit_hard_negative",
            "VND-WASHER-10-PC",
            "Flat Washer 10mm SS 304",
            "PCS",
            "po_washer_10mm_pcs",
            ["po_washer_10mm_box"],
        ),
        (
            "Q65",
            "unit_hard_negative",
            "VND-ANCHOR-10-BX",
            "Anchor Fastener 10mm Carbon Steel",
            "BOX",
            "po_anchor_10mm_box",
            ["po_anchor_10mm"],
        ),
        (
            "Q66",
            "unit_hard_negative",
            "VND-ANCHOR-10-EA",
            "Anchor Fastener 10mm Carbon Steel",
            "PCS",
            "po_anchor_10mm",
            ["po_anchor_10mm_box"],
        ),
        (
            "Q67",
            "unit_hard_negative",
            "VND-VALVE-25-CTN",
            "Forged Brass Ball Valve 25mm",
            "CTN",
            "po_valve_25mm_ctn",
            ["po_valve_25mm_brass"],
        ),
        (
            "Q68",
            "unit_hard_negative",
            "VND-VALVE-25-PC",
            "Forged Brass Ball Valve 25mm",
            "NOS",
            "po_valve_25mm_brass",
            ["po_valve_25mm_ctn"],
        ),
        (
            "Q69",
            "unit_hard_negative",
            "VND-TAPE-12-PKT",
            "PTFE Thread Seal Tape 12mm",
            "PKT",
            "po_ptfe_tape_12mm_pkt",
            ["po_ptfe_tape_12mm_roll"],
        ),
        (
            "Q70",
            "unit_hard_negative",
            "VND-TAPE-12-RL",
            "PTFE Thread Seal Tape 12mm",
            "ROLL",
            "po_ptfe_tape_12mm_roll",
            ["po_ptfe_tape_12mm_pkt"],
        ),
        (
            "Q71",
            "unit_hard_negative",
            "VND-TUBE-8-RL",
            "Pneumatic PU Tube 8mm Blue",
            "ROLL",
            "po_tube_8mm_roll",
            ["po_tube_8mm_mtr"],
        ),
        (
            "Q72",
            "unit_hard_negative",
            "VND-CLAMP-25-BX",
            "Worm Drive Hose Clamp 25mm SS 304",
            "BOX",
            "po_clamp_25mm_box",
            ["po_clamp_25mm_304"],
        ),
    ]
    return [_q(*row) for row in specs]


def _exact_match_rank(query: dict[str, Any], catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    q_sku = normalize_sku(query["query_sku"])
    hits = [
        {
            "purchase_order_line_id": item["id"],
            "sku_norm": item["sku_norm"],
            "score": 1.0,
            "attribute_compatible": True,
        }
        for item in catalog
        if normalize_sku(item["sku_norm"]) == q_sku
    ]
    return hits[:3]


def _difflib_rank(query: dict[str, Any], catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    q_str = f"{query['query_sku']} {query['query_desc']}".lower().strip()
    scored: list[dict[str, Any]] = []
    for item in catalog:
        c_str = f"{item['sku_norm']} {item['description']}".lower().strip()
        ratio = difflib.SequenceMatcher(None, q_str, c_str).ratio()
        scored.append(
            {
                "purchase_order_line_id": item["id"],
                "sku_norm": item["sku_norm"],
                "score": round(ratio, 4),
                "attribute_compatible": True,
            }
        )
    scored.sort(key=lambda r: r["score"], reverse=True)
    return scored[:3]


def _evaluate_method(
    name: str,
    queries: list[dict[str, Any]],
    rank_fn: Any,
    check_attr_gate: bool = False,
) -> dict[str, Any]:
    top1_hits = 0
    top3_hits = 0
    rr_sum = 0.0
    hn_total = 0
    hn_pass = 0
    errors: list[dict[str, Any]] = []

    t0 = time.perf_counter()
    for q in queries:
        results = rank_fn(q)
        pred_ids = [r["purchase_order_line_id"] for r in results]
        expected_id = q["expected_id"]

        if pred_ids and pred_ids[0] == expected_id:
            top1_hits += 1
        elif len(errors) < 5:
            errors.append(
                {
                    "query_id": q["id"],
                    "category": q["category"],
                    "query_sku": q["query_sku"],
                    "query_desc": q["query_desc"],
                    "query_unit": q["query_unit"],
                    "expected_id": expected_id,
                    "predicted_top1": pred_ids[0] if pred_ids else None,
                    "predicted_top1_sku": results[0]["sku_norm"] if results else None,
                }
            )

        if expected_id in pred_ids[:3]:
            top3_hits += 1
            rank_pos = pred_ids[:3].index(expected_id) + 1
            rr_sum += 1.0 / rank_pos

        if q["hard_negative_ids"]:
            hn_total += 1
            hn_set = set(q["hard_negative_ids"])
            top1_ok = bool(pred_ids) and pred_ids[0] == expected_id
            if check_attr_gate:
                gate_ok = all(
                    (r["attribute_compatible"] is False)
                    for r in results
                    if r["purchase_order_line_id"] in hn_set
                )
            else:
                gate_ok = bool(pred_ids) and pred_ids[0] not in hn_set
            if top1_ok and gate_ok:
                hn_pass += 1

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    n = len(queries)
    return {
        "method": name,
        "dataset_size": n,
        "top1_accuracy": round(top1_hits / n, 4),
        "top3_recall": round(top3_hits / n, 4),
        "mrr": round(rr_sum / n, 4),
        "hard_negative_queries": hn_total,
        "hard_negative_pass_rate": round(hn_pass / hn_total, 4) if hn_total else 1.0,
        "total_latency_ms": round(elapsed_ms, 3),
        "avg_latency_ms": round(elapsed_ms / n, 4),
        "error_examples": errors,
    }


def run_benchmark() -> dict[str, Any]:
    catalog = build_po_catalog()
    queries = build_heldout_queries()

    t_fit0 = time.perf_counter()
    tfidf_ranker = CharNgramTfIdfRanker(catalog)
    fit_ms = round((time.perf_counter() - t_fit0) * 1000.0, 3)

    exact_res = _evaluate_method(
        "Exact Match (Normalized SKU)",
        queries,
        lambda q: _exact_match_rank(q, catalog),
        check_attr_gate=False,
    )
    difflib_res = _evaluate_method(
        "Fuzzy Baseline (difflib.SequenceMatcher)",
        queries,
        lambda q: _difflib_rank(q, catalog),
        check_attr_gate=False,
    )
    tfidf_res = _evaluate_method(
        "CharNgramTfIdfRanker (3..5 char + token + attribute gate)",
        queries,
        lambda q: tfidf_ranker.rank(
            query_sku=q["query_sku"],
            query_desc=q["query_desc"],
            query_unit=q["query_unit"],
            top_k=3,
        ),
        check_attr_gate=True,
    )
    tfidf_res["index_build_ms"] = fit_ms

    by_category: dict[str, dict[str, Any]] = {}
    for cat in sorted({q["category"] for q in queries}):
        sub_q = [q for q in queries if q["category"] == cat]
        by_category[cat] = _evaluate_method(
            f"CharNgramTfIdfRanker[{cat}]",
            sub_q,
            lambda q: tfidf_ranker.rank(
                query_sku=q["query_sku"],
                query_desc=q["query_desc"],
                query_unit=q["query_unit"],
                top_k=3,
            ),
            check_attr_gate=True,
        )

    env_context = {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cpu_count": os.cpu_count() or 1,
    }

    report = {
        "catalog_size": len(catalog),
        "dataset_size": len(queries),
        "environment": env_context,
        "results": [exact_res, difflib_res, tfidf_res],
        "category_breakdown": by_category,
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    report = run_benchmark()
    env = report["environment"]
    print(
        f"=== InvoiceAI SKU Matching Benchmark "
        f"(n={report['dataset_size']}, catalog={report['catalog_size']}) ==="
    )
    print(
        f"Environment: Python {env['python_version']} | {env['platform']} | "
        f"CPU={env['machine']} ({env['cpu_count']} cores)"
    )
    print("-" * 100)
    print(
        f"{'Method':<54} {'Top-1':>8} {'Top-3':>8} {'MRR':>8} {'HN Pass':>9} {'Latency/q':>10}"
    )
    print("-" * 100)
    for res in report["results"]:
        print(
            f"{res['method']:<54} "
            f"{res['top1_accuracy']*100:>7.1f}% "
            f"{res['top3_recall']*100:>7.1f}% "
            f"{res['mrr']:>8.4f} "
            f"{res['hard_negative_pass_rate']*100:>8.1f}% "
            f"{res['avg_latency_ms']:>8.3f}ms"
        )
    print("-" * 100)
    print("Concrete Error Examples:")
    for res in report["results"]:
        print(f"\n[{res['method']}] ({len(res['error_examples'])} sample errors shown)")
        if not res["error_examples"]:
            print("  None (100% Top-1 accuracy on held-out queries)")
        for err in res["error_examples"]:
            print(
                f"  - {err['query_id']} ({err['category']}): "
                f"'{err['query_sku']}' / '{err['query_desc']}' [{err['query_unit']}] -> "
                f"predicted={err['predicted_top1']} ({err['predicted_top1_sku']}), "
                f"expected={err['expected_id']}"
            )
    print(f"\nSaved JSON report to: {REPORT_PATH}")


if __name__ == "__main__":
    main()
