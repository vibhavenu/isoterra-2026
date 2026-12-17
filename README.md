# Isoterra: Urban Heat Intelligence for India

**Explain → Cool → Prevent.** One physics-informed heat model, three decision engines, any neighbourhood in India.

| Engine | What it does |
|---|---|
| National screening | India-wide summer heat (MODIS day and night, 1 km) and population (WorldPop, 100 m), live from Earth Engine |
| 01 Explain | 30 m digital twin of any 1.9 km block: heat drivers per cell, day–night metrics (`thermo/heat.py`: accumulation, night retention, overnight recovery, night exposure), plain-language explanations (why vulnerable / what drives it / why this action), data-confidence labels. **Historical validation** (`thermo/validate.py`: blocks built up or greened 2016–18 → 2023–25 vs unchanged controls, difference-in-differences) is quoted in the guided demo and the Prevent report |
| 02 Cool | Siting engine (`thermo/siting.py`): 8 interventions (street trees, tree clusters, Miyawaki forests, cool roofs, green roofs, cool pavement, permeable paving, shade structures), each with physical suitability rules → where it fits and how much per 30 m block. Budget optimiser outputs sited, quantified work orders (CSV/GeoJSON), benchmarked against hottest-first, random, cool-roofs-only and trees-only. The app plans the most cooling for a fixed budget; the API also supports a fixed cooling target at minimum cost. Lifecycle costing (lifespan, maintenance, water, years to maturity) |
| 03 Prevent | `thermo/accounting.py`: before/after simulation with building-use operational heat profiles, day and night thermal liability, Heat Impact Radius (100/250/500 m), species-aware cooling debt, alternative designs at equal floor area, Thermal Impact Budget search over design levers, heat-neutrality check with residual burden, Urban Thermal Impact Statement |

## Unit costs (`thermo/siting.py` CATALOG)

Government rates are used where one is published. A user can enter a lower local quote, but the server never lets a government-rated item cost more than its rate.

| Intervention | ₹ per unit | Basis | Source |
|---|---|---|---|
| Street tree (sapling, guard, 5-yr care) | 5,100 / tree | Govt | BBMP tender ₹3,100 incl. 5-yr upkeep (Deccan Herald, 2025) + ₹2,000 guard |
| Tree in a cluster | 3,100 / tree | Govt | BBMP tender ₹3,100 incl. 5-yr upkeep |
| Miyawaki micro-forest | 600 / m² | Govt | Ahmedabad Municipal Corporation ~₹535/m² |
| Cool roof | 300 / m² | Govt | Telangana Cool Roof Policy 2023–28 (Schedule of Rates) |
| Permeable paving | 1,600 / m² | Govt | CPWD DSR 2023 item 16.68 (interlocking paver, laid) |
| Green roof | 7,500 / m² | Market | No govt rate; Indian extensive green-roof project |
| Cool pavement | 400 / m² | Market | No govt rate; cool-roof rate + traffic-grade coat |
| Shade structure | 4,500 / m² | Market | No govt rate; tensile bus-stop shades ₹3,800–5,200/m² |

Schools, hospitals and clinics get priority: residents in their blocks count three times, plus 50 people for pupils and patients. The plan result reports people cooled (by at least 0.2 °C), their average cooling, cost per person, and the gain over the best simple plan (hottest-first, roofs-only, trees-only or random). Cooling is ground surface temperature, with trees at maturity (about 15 years).

## 3D site-planning view

The **3D** button on the map (after opening an area) switches to a tilted MapLibre view. It shows Google Open Buildings v3 footprints extruded to the 2023 satellite-derived heights from Open Buildings 2.5D Temporal (`thermo/buildings.py`, cached per area). This is not LiDAR: there is no open LiDAR for Indian cities. What it shows depends on the tab:
- Explain: the ground between the grey buildings shows the selected heat layer.
- Cool: planned cool roofs and green roofs are recoloured, and trees, shade sails and treated pavement are drawn in place.
- Prevent: the proposed block is drawn at its footprint and height, with a Proposal / Redesign toggle, the trees kept, and the 100/250/500 m zones.

## Canyon heat study (`/canyon?id=basavanagudi`, `thermo/canyon.py`)

This is a 4 m, 3D map of heat trapped between buildings in one 600 m neighbourhood. The geometry comes only from Google Open Buildings 2.5D Temporal (2023 heights).
- **Per open-ground pixel:** sky view factor (16-direction horizon scan), canyon H/W and distance to the nearest wall.
- **Night trapping potential:** Oke (1981), ΔTmax = 15.27 − 13.88·SVF.
- **Daytime trapped heat:** Landsat surface warming of enclosed, unshaded ground.
- **Area choice:** `survey()` scored 12 Bengaluru neighbourhoods. Basavanagudi has the best tree-to-building balance (34% trees vs 29% footprint, the only one where trees exceed footprint), buildings tall enough to form canyons (mean 8.6 m, 90th percentile 14.6 m), and the largest internal temperature contrast (σ 1.5 °C).
- **Result:** unshaded ground that is enclosed (SVF < 0.8) is 0.8 °C hotter than open ground, and SVF correlates with surface temperature at r = −0.54.

## Tests

`python tests/accuracy_test.py` checks every analysed area. Results go to `tests/accuracy_report.json`. It tests:
- model error on unseen blocks against a naive guess;
- past real-world change (the table above);
- physics directions: trees and bright roofs cool; paving, and trees replaced by buildings, heat;
- the cooling planner: never cools less than simple strategies (hottest-first, random, roofs-only, trees-only), more budget gives more cooling, nothing on water, at most 2 interventions per block;
- the new-building check: a bigger building adds more heat, and the fix always helps.

## Run
```
pip install -r requirements.txt
earthengine authenticate          # once
python server.py                  # -> http://localhost:8000
```
`config.json` holds the Earth Engine Cloud project ID.

## How an area is built (`thermo/ingest.py`, ~30–90 s)
Landsat 8/9 LST (Mar–May 2023–25) · MODIS night LST downscaled to 30 m (city-wide 1 km regression) · Sentinel-2 NDVI + albedo ·
ESA WorldCover · Google Open Buildings 2.5D · WorldPop R2025A (2024) · OSM schools/hospitals/clinics.
Model (`thermo/model.py`): gradient boosting with physical monotonic constraints; spatial block CV. The cool-roof effect is set per area: a published value (0.6 °C surface cooling per +0.1 reflectivity, range 0.3–1.0 across studies) averaged with that area's own satellite evidence, weighted by how certain each is (`roof_effect()` in `thermo/model.py`).
Areas are cached in `data/areas/<id>/`.

## Validation results (real data, 2016–18 → 2023–25)

| Area | Changed blocks | Direction correct | r | MAE (model / no-change) |
|---|---|---|---|---|
| Bengaluru · Koramangala | 432 | 78% | 0.59 | 1.11 / 1.51 °C |
| Mumbai · Dharavi | 112 | 77% | 0.50 | 0.84 / 0.78 °C |
| Delhi · Connaught Place | 193 | 78% | 0.29 | 0.66 / 0.89 °C |

Surface temperature (Landsat), not air temperature or UTCI. Operational heat uses parametric profiles; shade and operational-heat effects are physics priors; costs are indicative.
