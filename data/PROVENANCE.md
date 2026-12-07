# Data Provenance

All procurement scenarios under `data/` are derived from publicly available engineering standards and federal/institutional guide specifications. Vendor names, bid prices, and planted deviations/exclusions/schedule traps are synthetic evaluation constructs modeled on realistic commercial procurement patterns.

## 1. `data/switchgear_480v/` — 480V Main-Tie-Main Switchgear Package
- **Reference Standards**:
  - **UL 1558** (*Metal-Enclosed Low-Voltage Power Circuit Breaker Switchgear*)
  - **IEEE C37.20.1** (*Standard for Metal-Enclosed Low-Voltage (1000 Vac and below, 3200 Vdc and below) Power Circuit Breaker Switchgear*)
  - **NEMA 250** (*Enclosures for Electrical Equipment — NEMA 3R*)
  - **IBC / ASCE 7** (*International Building Code / Minimum Design Loads and Associated Criteria for Buildings and Other Structures* — seismic qualification)
- **Public Guide Spec Basis**: UFGS 26 23 00 (*Low-Voltage Switchgear*, Whole Building Design Guide — https://www.wbdg.org/ffc/dod/unified-facilities-guide-specifications-ufgs).

## 2. `data/transformer_2500kva/` — 2500 kVA Liquid-Filled Pad-Mounted Transformer Package
- **Reference Standards**:
  - **IEEE C57.12.00** (*Standard General Requirements for Liquid-Immersed Distribution, Power, and Regulating Transformers*)
  - **IEEE C57.12.34** (*Requirements for Pad-Mounted, Compartmental-Type, Self-Cooled, Three-Phase Distribution Transformers, 10 MVA and Smaller*)
  - **IEEE C57.12.28** (*Pad-Mounted Equipment — Enclosure Integrity*)
  - **IEEE C57.12.90** (*Standard Test Code for Liquid-Immersed Distribution, Power, and Regulating Transformers*)
  - **IEEE C57.154** (*Standard for the Design, Testing, and Application of Liquid-Immersed Distribution, Power, and Regulating Transformers Using High-Temperature Insulation Systems and Operating at Elevated Temperatures* — natural ester FR3 fluid >= 300°C fire point)
  - **DOE 10 CFR Part 431, Subpart K** (*Energy Conservation Program for Distribution Transformers* — https://www.ecfr.gov/current/title-10/chapter-II/subchapter-D/part-431/subpart-K)
- **Public Guide Spec Basis**: UFGS 26 12 19 (*Pad-Mounted, Liquid-Filled, Medium-Voltage Transformers*, Whole Building Design Guide — https://www.wbdg.org/ffc/dod/unified-facilities-guide-specifications-ufgs).

## 3. `data/chiller_500ton/` — 500-Ton Water-Cooled Centrifugal Chiller Package
- **Reference Standards**:
  - **AHRI Standard 550/590 (I-P)** (*Performance Rating of Water-Chilling and Heat Pump Water-Heating Packages Using the Vapor Compression Cycle* — https://www.ahrinet.org)
  - **ASHRAE Standard 90.1** (*Energy Standard for Buildings Except Low-Rise Residential Buildings*, Section 6 / Table 6.8.1-3 Water-Chilling Packages efficiency limits)
  - **ASHRAE Standard 15 & Standard 34** (*Safety Standard for Refrigeration Systems* & *Designation and Safety Classification of Refrigerants*, R-1233zd(E))
  - **ASME Boiler and Pressure Vessel Code, Section VIII** (pressure vessel construction & marine water boxes)
- **Public Guide Spec Basis**:
  - UFGS 23 64 10 (*Water Chillers, Vapor Compression Type*, Whole Building Design Guide — https://www.wbdg.org/ffc/dod/unified-facilities-guide-specifications-ufgs)
  - VA Master Specification Section 23 64 00 (*Packaged Water Chillers*, U.S. Department of Veterans Affairs Technical Information Library — https://www.cfm.va.gov/til/spec.asp).

## 4. `data/generator_1000kw/` — 1000 kW Diesel Standby Generator Package (Held-Out)
- **Reference Standards**:
  - **NFPA 110** (*Standard for Emergency and Standby Power Systems*, Level 1, Type 10)
  - **UL 2200** (*Standard for Stationary Engine Generator Assemblies*) & **UL 142** (*Steel Aboveground Tanks for Flammable and Combustible Liquids*)
  - **UL 489** (*Molded-Case Circuit Breakers*)
  - **EPA 40 CFR Part 60 / Part 1039** (*Tier 4 Final Stationary Compression Ignition Engine Emissions*)
  - **IBC / ASCE 7** (seismic qualification)
- **Public Guide Spec Basis**: UFGS 26 32 13.00 10 (*Engine-Generator Set Station*, Whole Building Design Guide — https://www.wbdg.org/ffc/dod/unified-facilities-guide-specifications-ufgs).

## 5. `data/ups_500kva/` — 500 kVA Three-Phase Double-Conversion UPS Package (Held-Out)
- **Reference Standards**:
  - **UL 1778** (*Standard for Uninterruptible Power Systems*)
  - **UL 9540A** (*Test Method for Evaluating Thermal Runaway Fire Propagation in Battery Energy Storage Systems*)
  - **IEEE 519** (*Standard for Harmonic Control in Electric Power Systems*, < 5% THDi)
  - **IEC 62040-3** (VFI-SS-111 double-conversion classification)
- **Public Guide Spec Basis**: UFGS 26 33 53 (*Static Uninterruptible Power Supply*, Whole Building Design Guide — https://www.wbdg.org/ffc/dod/unified-facilities-guide-specifications-ufgs).
