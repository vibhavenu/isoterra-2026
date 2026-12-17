# Isoterra

### Urban Heat Intelligence for India
## Team

**Team Innovex (Team 8):** Vibha Venu, Tarun M, Sidharth P S, Shreya V Nair
## Project overview

Ever noticed how one street feels like an oven while the next one is bearable? We built Isoterra to find out why, and what can be done about it.

Isoterra is a web app that uses satellite and map data to help with three things:

**Explain** where it's hot → **Cool** it within a budget → **Prevent** new buildings from making it worse

It's meant for city planners, local governments and builders, but you don't need to be an expert to use it.

## Key features

- **Street-level heat map:** day and night temperature for every 30 m square.
- **Plain-language reasons:** click any square to see why it's hot.
- **Cooling planner:** set a budget and get a plan for where to plant trees, treat roofs or add shade, with costs.
- **New building check:** see how much heat a planned building would add, and how to design it better.
- **3D view:** look around the neighbourhood with its buildings standing up.
- **All-India view:** summer heat and population across the country.
- **Downloads:** work orders for the cooling plan and a heat report for new buildings.

## How it works (our workflow)

1. **Collect the data.** We get satellite images, building shapes and population figures through Google Earth Engine, and schools and hospitals from OpenStreetMap.
2. **Cut the area into squares.** Each neighbourhood (about 1.9 km × 1.9 km) becomes 4,096 squares, each 30 m wide.
3. **Sharpen the night data.** Night-time satellite readings are blurry (1 km), so we estimate finer detail using greenery, water and buildings.
4. **Train the model.** A machine learning model learns how trees, paving, roofs and buildings change ground temperature. We also give it basic physics rules, so that more trees should mean cooler, not hotter.
5. **Explain.** For each square, the app works out what is pushing the temperature up.
6. **Plan the cooling.** It checks which options actually fit each square, then picks the mix that helps the most people within the budget. Schools, hospitals and clinics get priority.
7. **Check new buildings.** It compares the area before and after, then looks for a cooler design with the same floor space.
8. **Test ourselves.** We compared our predictions with what satellites recorded between 2016–18 and 2023–25.

**The 8 cooling options:** street trees, tree clusters, Miyawaki (dense mini) forests, cool roofs, green roofs, cool pavement, water-absorbing paving and shade structures.

## Setup and installation

**You need**
- Python 3
- Git (or download the ZIP from GitHub)
- A Google Earth Engine account with a Google Cloud project (free for non-commercial use)
- An internet connection

**Steps**

1. Download the project
```
git clone https://github.com/vibhavenu/isoterra-2026.git
cd isoterra-2026
```
2. Install the required packages
```
pip install -r requirements.txt
```
3. Sign in to Earth Engine (only once)
```
earthengine authenticate
```
4. Open `config.json` and replace our project ID with your own Google Cloud project ID.
5. Start the app
```
python server.py
```
6. Open http://localhost:8000 in your browser.

> You need to sign in to Earth Engine even to view the ready-made areas, because the app connects to it when it starts.

## How to use it

1. **Take the tour.** Press **Guided demo (2 min)**.
2. **Choose a place.** Pick one of the ready-made areas, or search or click anywhere in India and press **Run 30 m analysis** (takes a minute or two).
3. **Explain.** In **01 Explain**, switch between day heat, night heat, trees and more. Click a square to see why it's hot.
4. **Cool.** In **02 Cool**, set your budget and press **Make cooling plan**. You can download the work orders.
5. **Prevent.** In **03 Prevent**, click inside the orange box to place a building, choose its type and floors, and run the check. You'll see its heat score, a better design and a report to download.
6. Press **3D** any time for a tilted view.

## Technologies used

- **Server:** Python, FastAPI, Uvicorn
- **Data and machine learning:** Google Earth Engine, scikit-learn, NumPy, pandas, SciPy
- **Web pages:** HTML, CSS, JavaScript
- **Maps and charts:** Leaflet, MapLibre GL, Chart.js

## Data sources

| Data | Used for | Reference |
|---|---|---|
| Landsat 8 and 9 | Daytime ground temperature | [Landsat 8](https://developers.google.com/earth-engine/datasets/catalog/LANDSAT_LC08_C02_T1_L2), [Landsat 9](https://developers.google.com/earth-engine/datasets/catalog/LANDSAT_LC09_C02_T1_L2) |
| MODIS temperature | Night temperature and all-India heat | [MOD11A1](https://developers.google.com/earth-engine/datasets/catalog/MODIS_061_MOD11A1), [MOD11A2](https://developers.google.com/earth-engine/datasets/catalog/MODIS_061_MOD11A2) |
| MODIS greenery and water | Sharpening night temperature | [MOD13Q1](https://developers.google.com/earth-engine/datasets/catalog/MODIS_061_MOD13Q1), [MOD44W](https://developers.google.com/earth-engine/datasets/catalog/MODIS_MOD44W_MOD44W_005_2000_02_24) |
| GHSL | Sharpening night temperature (buildings) | [Built-up area](https://developers.google.com/earth-engine/datasets/catalog/JRC_GHSL_P2023A_GHS_BUILT_S), [Height](https://developers.google.com/earth-engine/datasets/catalog/JRC_GHSL_P2023A_GHS_BUILT_H) |
| Sentinel-2 | Greenery and how much sunlight surfaces reflect | [Sentinel-2](https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_S2_SR_HARMONIZED) |
| ESA WorldCover | Paved land, water and tree cover | [WorldCover](https://developers.google.com/earth-engine/datasets/catalog/ESA_WorldCover_v200) |
| Google Open Buildings | Building shapes and heights | [Shapes](https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_Research_open-buildings_v3_polygons), [Heights](https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_Research_open-buildings-temporal_v1) |
| WorldPop | Number of people | [WorldPop](https://hub.worldpop.org/) |
| OpenStreetMap | Schools, hospitals, clinics and place search | [OpenStreetMap](https://www.openstreetmap.org/copyright) |
| Esri World Imagery | Background satellite photos | [World Imagery](https://www.arcgis.com/home/item.html?id=10df2279f9684e4a9f6a7f08febac2a9) |

**Costs** use published government rates where we found them ([Bengaluru tender](https://www.deccanherald.com/india/karnataka/bengaluru/cracks-in-bengalurus-green-goals-3606627), [Ahmedabad Municipal Corporation](https://citizenmatters.in/miyawaki-urban-forests-floating-gardens-on-sabarmati-in-ahmedabad/), [Telangana Cool Roof Policy](https://telanganatoday.com/indias-first-cool-roof-policy-launched-in-telangana), [CPWD rates](https://quickboq.in/dsr/civil/2023/chapter/road-work/)) and market estimates for the rest ([green roofs](https://www.indiaspend.com/explainers/explained-as-indoor-heat-rises-can-india-turn-to-green-roofs-867308), [shade structures](https://www.meridianinfra.org/bus-stop-tensile-structure-9355369.html)).

## How accurate is it?

- On places the model had never seen, it was typically off by about **0.8 °C**. A simple guess is off by about 1.3 °C. It did better than the guess in all 16 tested areas.
- Where land was actually built on or greened, it got "warmer or cooler" right about **7 times in 10**.
- To run the tests yourself: `python tests/accuracy_test.py`

## Things to keep in mind

- Temperatures are for ground and roof surfaces seen from space, not the air temperature you feel.
- Costs are estimates.
- Building heights and night temperatures are estimated from satellite data.
- Tree cooling assumes fully grown trees (about 15 years).

## Project files

```
server.py      starts the app
thermo/        heat model, cooling planner and building check
web/           the screens you see
data/          areas already analysed
tests/         accuracy checks
config.json    your Earth Engine project ID
```
