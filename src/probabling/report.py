"""Self-contained interactive SVG report. No tile server or telemetry."""

from importlib.resources import files


def render(net, start, end, req, baselines, choices):
    def xy(p):
        return f"{(p[1] - 12.27) * 6950:.1f},{(51.39 - p[0]) * 11120:.1f}"

    roads = [[], []]
    seen = set()
    for e in net.edges:
        key = (e.way, min(e.start, e.end), max(e.start, e.end))
        if key in seen:
            continue
        seen.add(key)
        major = e.road in {"primary", "trunk", "motorway", "secondary"}
        roads[major].append("M" + " ".join(map(xy, e.shape)))
    layers = "".join(
        f'<path d="{"".join(parts)}" stroke="{color}" stroke-width="{width}"/>'
        for parts, color, width in zip(
            roads, ["#cbd6d6", "#adbdc0"], [1.6, 3.8], strict=True
        )
    )

    def dot(node, label, color, r=19):
        return f'<g transform="translate({xy(net.coords[node])})"><circle r="{r}" fill="{color}" stroke="white" stroke-width="4"/><text y="8" text-anchor="middle" fill="white" font-size="24" font-weight="bold">{label}</text></g>'

    for station in net.stations:
        layers += dot(station, "+", "#117467")
    cards = ""
    paths = ""
    plans = choices + [r for r, _ in baselines.values()]
    for i, r in enumerate(plans):
        edges = [net.edges[j] for j in r.plan.path]
        points = " ".join(xy(point) for e in edges for point in e.shape)
        extra = "".join(
            dot(s.node, number, "#007965", 28) for number, s in enumerate(r.sessions, 1)
        )
        itinerary = "".join(
            f"<div>Stop {number} · +{s.charge:.2f} kWh · {s.minutes:.1f} min</div>"
            for number, s in enumerate(r.sessions, 1)
        )
        paths += f'<g id="line{i}" class="route"><polyline points="{points}" stroke="white" stroke-width="16"/><polyline points="{points}" stroke="#5742d1" stroke-width="9"/>{extra}</g>'
        if i >= len(choices):
            continue
        label = "ABC"[i]
        estimated = sum(e.km for e in edges if e.estimated)
        prob = "" if r.on_time is None else f" · {r.on_time:.1%} on time"
        charge = f"+{r.charge:.2f} kWh" if r.charge else "No stop"
        text = "Recommended" if i == 0 else "Alternative"
        dt = r.minutes - choices[0].minutes
        saved = choices[0].euros - r.euros
        if dt > 0 and saved > 0:
            text = f"Saves €{saved:.3f} for {dt:.1f} extra min · break-even €{saved / dt:.3f}/min"
        cards += f"""<button class="card" onclick="selectPlan({i})"><small>{label} &nbsp; / &nbsp; {r.plan.profile} · {r.km:.1f} km · {charge}</small>
        <strong>{r.minutes:.1f} min <span>€{r.euros:.2f}</span></strong>
        <div>95th percentile {r.p95:.1f} min{prob}</div>
        <div>{r.drive:.1f} driving + {r.pause:.1f} break · {r.kwh:.2f} kWh</div>
        <div>€{r.generalized:.2f} incl. time · {r.reach:.3%} reach</div>
        <div>{estimated:.1f} km with assumed speed limits</div>
        {itinerary}<b>{text}</b></button>"""
    layers += paths + dot(start, "S", "#203548", 25) + dot(end, "F", "#203548", 25)
    table = ""
    rows = [
        (key, v[0], len(choices) + i) for i, (key, v) in enumerate(baselines.items())
    ]
    for name, r, index in [*rows, ("Probabling", choices[0], 0)]:
        table += f"<tr><th><button onclick='selectPlan({index})'>{name}</button></th><td>{r.minutes:.1f}</td><td>{r.p95:.1f}</td><td>€{r.generalized:.2f}</td><td>€{r.score:.2f}</td><td>{r.status}</td></tr>"
    summary = f"{req.battery:g} kWh available · €{req.vot:.2f}/min · {req.mode} · {req.reach:.2%} range target"
    summary += (
        f" · {req.capacity:g} kWh pack · {req.curve} · {req.charger_kw:g} kW stations"
    )
    if req.max_stops is not None:
        summary += f" · Stop limit {req.max_stops}"
    if req.deadline is not None:
        summary += f" · {req.deadline:g} min budget ({req.confidence:.0%} target)"
    html = files("probabling").joinpath("report.html").read_text()
    return (
        html.replace("@summary", summary)
        .replace("@layers", layers)
        .replace("@cards", cards)
        .replace("@table", table)
    )
