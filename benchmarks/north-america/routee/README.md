# Energy checks against RouteE-Powertrain

The [comparison protocol](../../holdout/README.md#whole-network-energy-comparison-with-routee)
was fixed before running the external forests. The planner's previous
Michigan outcomes were known.

Holden, Reinicke, Hoshiko and Gonder, [*Route Energy Prediction (RouteE)
Powertrain Validation Report*](https://doi.org/10.2172/2583489), NREL,
June 2025, discuss the roles of link speed, signed grade and road priority
([report](https://www.osti.gov/servlets/purl/2583489), pp. viii and
18–19). Their best feature set used all three. We used the catalog's
two-feature speed and grade forests for the matching vehicle families.

We used [RouteE-Powertrain 2.2.0](https://pypi.org/project/routee.powertrain/2.2.0/)
with a pinned [model library](https://huggingface.co/NatLabRockies/routee-powertrain-model-library/tree/4fcbf7ddacb80a4fa7c1407d37157859887a401f)
and SHA-256 verification of the model descriptions and ONNX files. The
package applies a physical bound and a real-world adjustment of 1.3958.
The adjustment reflects additional factors including weather and cabin
loads averaged across vehicles. We retained the published transformation.
We cannot establish the exact training population of these legacy models.

## Whole-network comparison

Both models predict lower total energy at eco speed. The size of the
saving depends strongly on the model. The [network results](energy.json)
cover **116,947,851 directed links**, including copies for turns. Each
link has equal multiplicity, so the results weight road length, without
traffic or trip frequencies. The [cell results](energy.csv.gz) assign
each link to the one-degree cell of its head. All 2,539 cells match
the earlier road audit. The planner uses its default noon settings with
calibrated speed caps and terrain. RouteE sees the same distances, nominal
speeds including junction delays and signed grades. We retained the
different vehicle versions. RouteE's 2022 rear-wheel drive Model 3
has 57 kWh usable, while our preset models the Long Range.

Cruise speed changes on 9,726,404 links covering 3,131,440.3 directed
km (12.98%). The table sums normal minus eco energy over just those
links. Opposite signs require both changes to be nonzero. An unchanged
prediction by either model does not count as disagreement in direction.

| Family | Planner kWh saved | RouteE kWh saved | Planner Wh/km saved | RouteE Wh/km saved | Opposite signs by length |
| --- | ---: | ---: | ---: | ---: | ---: |
| Leaf | 59,848.1 | 35,069.6 | 19.11 | 11.20 | 0.19% |
| Model 3 | 38,654.6 | 11,104.2 | 12.34 | 3.55 | 3.25% |

The largest mean absolute gaps occur on residential roads. These account
for 43.4% of directed length. A check on a flat 1 km link shows how
sensitive the external predictions are to local speed. At 20 km/h
RouteE returns 33.68 Wh for the Leaf and 40.15 Wh for the Model 3. At
40 km/h those estimates rise to 138.46 and 132.78 Wh. At 20 km/h on a
1% descent the estimates are −4.66 and −7.57 Wh. Use
`predict(np.array([1 / 1.609344]), np.array([20 / 1.609344]), np.array([-1.0]))`
with the callable returned by
[`external_model`](../../../scripts/continent/routee_energy.py) to
repeat the last case in kWh. We kept negative RouteE values. They
occurred on 16,151,746 Leaf links (12.93% of distance) at normal speed
and 16,166,859 (12.96%) at eco speed. The Model 3 counts were 13,733,860
(11.73%) and 13,735,103 (11.74%). The planner bounds downhill credits
so its link weights stay positive.

**Interpretation.** These differences compare predictions across vehicle
versions, training assumptions and energy models. For instance, on
motorways at normal speed, mean Model 3 consumption differs by only
2.4 Wh/km, yet the RouteE prediction exceeds our nominal upper quantile
over 12.61% of the distance. Neither a small mean difference nor a small
exceedance share validates the 99.9% probability. Only the Michigan
panel below compares routed estimates with measured battery use.

Each pair below shows **normal / eco**. Consumption and the sum of
absolute link differences divided by length are in Wh/km. **Above**
measures the share of all directed km where RouteE exceeds 1.27637
times nominal planner energy. **Opposite** uses only km where speed
changes. Figures rounded to 0.00% can include nonzero distances.

### Leaf family

| Class | Directed km | Planner | RouteE | Abs. gap | Above | Opposite |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| All | 24,130,827.8 | 167.2 / 164.7 | 87.8 / 86.4 | 82.9 / 82.2 | 0.45% / 0.51% | 0.19% |
| Motorway | 327,055.3 | 196.2 / 162.4 | 207.6 / 175.8 | 25.4 / 26.3 | 5.36% / 6.48% | 0.01% |
| Trunk | 422,154.3 | 177.0 / 153.5 | 178.2 / 157.9 | 19.4 / 21.3 | 1.74% / 4.26% | 0.14% |
| Primary | 912,707.2 | 169.4 / 157.0 | 154.5 / 146.9 | 23.0 / 21.3 | 0.00% / 0.00% | 0.37% |
| Secondary | 1,421,860.3 | 163.4 / 156.7 | 145.4 / 141.8 | 23.5 / 21.9 | 0.00% / 0.00% | 0.35% |
| Tertiary | 2,735,020.1 | 161.6 / 159.2 | 111.7 / 110.8 | 51.1 / 49.7 | 0.00% / 0.00% | 0.14% |
| Unclassified | 4,677,343.8 | 169.6 / 167.7 | 84.8 / 84.6 | 85.5 / 83.8 | 0.00% / 0.00% | 0.00% |
| Residential | 10,461,934.6 | 162.2 / 162.0 | 53.5 / 53.5 | 108.8 / 108.6 | 0.00% / 0.00% | 0.02% |
| Living street | 18,164.5 | 197.4 / 197.3 | 133.6 / 133.6 | 64.4 / 64.4 | 0.19% / 0.19% | 0.00% |
| Service | 3,093,614.2 | 181.1 / 181.0 | 114.2 / 114.2 | 79.6 / 79.5 | 2.67% / 2.67% | 0.04% |
| Road | 3,675.5 | 198.5 / 198.5 | 181.2 / 181.2 | 34.4 / 34.4 | 0.70% / 0.70% | 0.00% |
| Track | 57,297.9 | 214.3 / 214.2 | 166.6 / 166.6 | 59.8 / 59.8 | 1.54% / 1.54% | 0.00% |

### Model 3 family

| Class | Directed km | Planner | RouteE | Abs. gap | Above | Opposite |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| All | 24,130,827.8 | 166.9 / 165.3 | 101.4 / 100.9 | 70.1 / 69.3 | 0.77% / 0.85% | 3.25% |
| Motorway | 327,055.3 | 163.4 / 140.5 | 165.8 / 146.5 | 19.8 / 20.6 | 12.61% / 13.68% | 0.24% |
| Trunk | 422,154.3 | 154.1 / 138.6 | 148.6 / 142.1 | 21.3 / 21.4 | 2.44% / 5.89% | 2.45% |
| Primary | 912,707.2 | 156.6 / 148.6 | 142.4 / 140.9 | 23.8 / 20.2 | 0.00% / 0.00% | 3.28% |
| Secondary | 1,421,860.3 | 155.7 / 151.5 | 140.7 / 140.2 | 21.9 / 19.2 | 0.00% / 0.00% | 3.05% |
| Tertiary | 2,735,020.1 | 158.9 / 157.4 | 133.0 / 132.9 | 29.2 / 27.7 | 0.00% / 0.00% | 3.61% |
| Unclassified | 4,677,343.8 | 169.5 / 168.3 | 109.7 / 109.7 | 61.1 / 59.9 | 0.00% / 0.00% | 4.30% |
| Residential | 10,461,934.6 | 164.5 / 164.4 | 64.9 / 64.9 | 99.9 / 99.7 | 0.02% / 0.02% | 5.57% |
| Living street | 18,164.5 | 205.1 / 205.1 | 157.3 / 157.3 | 50.9 / 50.9 | 0.37% / 0.37% | 0.00% |
| Service | 3,093,614.2 | 187.3 / 187.3 | 138.8 / 138.8 | 67.0 / 67.0 | 4.09% / 4.09% | 12.77% |
| Road | 3,675.5 | 206.8 / 206.8 | 196.7 / 196.7 | 37.3 / 37.3 | 5.28% / 5.28% | 0.00% |
| Track | 57,297.9 | 224.5 / 224.4 | 183.9 / 184.0 | 62.2 / 62.2 | 10.26% / 10.26% | 20.28% |

## Michigan Leaf fragments

The [field results](field.json) use exactly the [earlier study's](../../field.json)
paths, local departure hours, sensor integration and date split. The
observations came from 2013 Leafs. The planner uses a 40 kWh Leaf preset
with 36 kWh usable. RouteE uses a 2016 Leaf with 21.6 kWh usable. Every
row uses the same road paths and speeds. The RouteE inputs include miles,
mph after modeled delays and signed grade in percent. We summed signed
link energy on each route, including negative values for regeneration.

On the 228 drives before July 2018, total measured kWh divided by total
estimated kWh gave factors of 1.07147 for the planner and 1.26872 for
RouteE. A constant reference uses 0.16820 kWh per **measured** km from
training, multiplied by **routed** km at prediction time. We reused the
same coefficients on both test subsets. Bias is predicted minus measured.
Errors below are per fragment in kWh. P95 uses linear interpolation.

| Model | Total kWh | Mean absolute error | Mean bias | P95 absolute error |
| --- | ---: | ---: | ---: | ---: |
| **All 92 later fragments**, 76.28 measured kWh | | | | |
| Constant rate | 90.27 | 0.249 | +0.152 | 0.708 |
| Planner | 94.82 | 0.303 | +0.201 | 0.935 |
| Planner scaled | 101.59 | 0.358 | +0.275 | 1.071 |
| RouteE | 84.49 | 0.292 | +0.089 | 0.961 |
| RouteE scaled | 107.20 | 0.445 | +0.336 | 1.518 |
| **69 within 10% of measured distance**, 56.27 measured kWh | | | | |
| Constant rate | 67.69 | 0.215 | +0.166 | 0.617 |
| Planner | 71.65 | 0.268 | +0.223 | 0.847 |
| Planner scaled | 76.77 | 0.327 | +0.297 | 1.007 |
| RouteE | 64.26 | 0.239 | +0.116 | 0.822 |
| RouteE scaled | 81.53 | 0.412 | +0.366 | 1.419 |

Both unscaled models overestimated total energy, especially on the
distance-matched subset. The local rate had the lowest mean absolute
error on both panels. Scaling worsened both models on both subsets.
Weather, vehicle versions, short journeys and the unknown paths limit
transfer. No preset or reliability threshold changed as a result.

## Reproduce

Prepare the [calibrated graph and terrain](../../../docs/north-america.md#build-the-network).
Install `7z` for the Michigan archives. The external package requires
Python 3.13 or earlier. Run these commands in the repository root.
The native extension uses an interpreter-specific filename, so a 3.14
build can remain in place.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export UV_PROJECT_ENVIRONMENT=artifacts/routee-env
routee_study() {
    uv run --python 3.13 --locked --group continent \
        --with routee.powertrain==2.2.0 python "$@"
}
routee_study scripts/continent/build.py --target engine
routee_study scripts/continent/routee_field.py
routee_study scripts/continent/routee_energy.py --resume
```

Outputs are in `artifacts/routee/`. The tools download the verified
public inputs on first use. Neither the optional predictor nor the raw
traces are required for normal planning or to test the published totals.

Roads © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under ODbL. [Michigan Vehicle Energy Dataset](https://github.com/gsoh/VED)
by Oh et al. See the [field methodology](../../../docs/calibration.md#battery-and-trip-measurements-in-michigan)
for sources, filters and limitations.
