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
