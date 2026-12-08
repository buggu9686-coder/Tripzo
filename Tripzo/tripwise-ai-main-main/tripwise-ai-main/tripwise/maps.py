"""PyDeck route map and Where-to-Where guide builders for TripWise AI."""
import math
import urllib.parse

import pandas as pd
import pydeck as pdk

from .config import DAY_COLORS


def _spread_duplicates(stops: list[dict]) -> list[dict]:
    """Offset pins slightly when multiple places share identical coordinates."""
    seen: dict[tuple[float, float], int] = {}
    out = []
    for st in stops:
        key = (round(st["lat"], 4), round(st["lon"], 4))
        idx = seen.get(key, 0)
        seen[key] = idx + 1
        if idx == 0:
            out.append({**st, "plot_lat": st["lat"], "plot_lon": st["lon"]})
        else:
            ang = math.radians(idx * 137.5)
            r = 0.002 * math.ceil(idx / 4)
            out.append({
                **st,
                "plot_lat": st["lat"] + r * math.sin(ang),
                "plot_lon": st["lon"] + r * math.cos(ang),
            })
    return out


def extract_route_stops_and_legs(itinerary: list[dict]) -> tuple[list[dict], list[dict]]:
    """Extract numbered scheduled stops and consecutive travel legs from an itinerary."""
    raw_stops: list[dict] = []
    for day_obj in itinerary:
        day_num = int(day_obj["day"])
        color = DAY_COLORS[(day_num - 1) % len(DAY_COLORS)]
        for s in day_obj.get("stops", []):
            if s.get("kind") == "visit" and s.get("lat") is not None and s.get("lon") is not None:
                seq = int(s.get("seq", len(raw_stops) + 1))
                raw_stops.append({
                    "day": day_num,
                    "seq": seq,
                    "name": s["what"],
                    "start": s["start"],
                    "end": s["end"],
                    "cost": float(s.get("cost", 0) or 0),
                    "activity": s.get("activity", "sightseeing"),
                    "rating": float(s.get("rating", 4.3) or 4.3),
                    "lat": float(s["lat"]),
                    "lon": float(s["lon"]),
                    "color": color,
                    "pin_text": str(seq),
                    "label": f"#{seq} {s['what']}",
                    "title": f"Day {day_num} · Stop #{seq}: {s['what']}",
                    "detail": f"{s['start']}-{s['end']} | {s.get('activity', 'visit')} | "
                              f"{'Rs ' + str(int(s.get('cost', 0))) if s.get('cost') else 'Free'}",
                })

    stops = _spread_duplicates(raw_stops)
    by_day: dict[int, list[dict]] = {}
    for st in stops:
        by_day.setdefault(st["day"], []).append(st)

    legs: list[dict] = []
    prev_day_last = None
    for day_num in sorted(by_day):
        day_list = by_day[day_num]
        color = DAY_COLORS[(day_num - 1) % len(DAY_COLORS)]
        if prev_day_last is not None and day_list:
            nxt = day_list[0]
            legs.append({
                "day": day_num,
                "from_seq": prev_day_last["seq"],
                "from_name": prev_day_last["name"],
                "to_seq": nxt["seq"],
                "to_name": nxt["name"],
                "path": [
                    [prev_day_last["plot_lon"], prev_day_last["plot_lat"]],
                    [nxt["plot_lon"], nxt["plot_lat"]],
                ],
                "color": [148, 163, 184],
                "is_transition": True,
                "title": f"Day {prev_day_last['day']} -> Day {day_num}",
                "detail": f"Next day start: {prev_day_last['name']} -> {nxt['name']}",
            })
        for i in range(len(day_list) - 1):
            a, b = day_list[i], day_list[i + 1]
            # Look up travel distance from itinerary travel entry if present
            dist_km = 0.0
            for s in itinerary[day_num - 1].get("stops", []):
                if s.get("kind") == "travel" and s.get("from_name") == a["name"] and s.get("to_name") == b["name"]:
                    dist_km = float(s.get("distance_km", 0.0))
                    break
            legs.append({
                "day": day_num,
                "from_seq": a["seq"],
                "from_name": a["name"],
                "to_seq": b["seq"],
                "to_name": b["name"],
                "distance_km": dist_km,
                "path": [[a["plot_lon"], a["plot_lat"]], [b["plot_lon"], b["plot_lat"]]],
                "color": color,
                "is_transition": False,
                "title": f"Day {day_num}: #{a['seq']} {a['name']} -> #{b['seq']} {b['name']}",
                "detail": f"Distance: {dist_km:.1f} km" if dist_km > 0 else "Local route leg",
            })
        if day_list:
            prev_day_last = day_list[-1]
    return stops, legs


def compute_view_state(
    lats: list[float],
    lons: list[float],
    pitch: int = 0,
    default_zoom: float = 11.5,
) -> pdk.ViewState:
    """Compute a centered PyDeck ViewState and zoom level from coordinates."""
    if not lats or not lons:
        return pdk.ViewState(latitude=15.49, longitude=73.83, zoom=10.5, pitch=pitch)
    min_la, max_la = min(lats), max(lats)
    min_lo, max_lo = min(lons), max(lons)
    span = max(max_la - min_la, max_lo - min_lo)
    if span > 35:
        zoom = 2.8
    elif span > 18:
        zoom = 4.0
    elif span > 8:
        zoom = 5.2
    elif span > 4:
        zoom = 6.3
    elif span > 1.5:
        zoom = 7.8
    elif span > 0.6:
        zoom = 9.2
    elif span > 0.2:
        zoom = 10.6
    elif span > 0.06:
        zoom = 12.0
    else:
        zoom = default_zoom
    return pdk.ViewState(
        latitude=(min_la + max_la) / 2.0,
        longitude=(min_lo + max_lo) / 2.0,
        zoom=zoom,
        pitch=pitch,
    )


def build_route_deck(
    destination: str,
    origin: str,
    origin_coords: tuple[float, float] | None,
    dest_coords: tuple[float, float] | None,
    itinerary: list[dict],
    ranked_df: pd.DataFrame,
    distance_km: float,
    transport: str,
    map_mode: str = "Places Route",
    day_filter: str = "All Days",
) -> pdk.Deck:
    """Build an interactive PyDeck route map for Origin -> Destination and Day-wise places."""
    stops, legs = extract_route_stops_and_legs(itinerary)

    if day_filter != "All Days":
        try:
            target_day = int(day_filter.replace("Day", "").strip())
            stops = [s for s in stops if s["day"] == target_day]
            legs = [lg for lg in legs if lg["day"] == target_day and not lg["is_transition"]]
        except ValueError:
            pass

    layers = []
    view_lats: list[float] = []
    view_lons: list[float] = []

    show_origin = map_mode in ("From → To", "Full Journey") and origin_coords and dest_coords
    show_places = map_mode in ("Places Route", "Full Journey")

    if show_origin:
        o_lat, o_lon = origin_coords
        d_lat, d_lon = dest_coords
        arc_df = pd.DataFrame([{
            "from_lat": o_lat,
            "from_lon": o_lon,
            "to_lat": d_lat,
            "to_lon": d_lon,
            "title": f"{origin} -> {destination}",
            "detail": f"One-way distance: ~{distance_km:,.0f} km via {transport}",
        }])
        layers.append(
            pdk.Layer(
                "ArcLayer",
                id="origin_dest_arc",
                data=arc_df,
                get_source_position="[from_lon, from_lat]",
                get_target_position="[to_lon, to_lat]",
                get_source_color=[16, 185, 129, 230],
                get_target_color=[99, 102, 241, 230],
                get_width=4,
                pickable=True,
            )
        )
        hub_rows = [{
            "lat": o_lat,
            "lon": o_lon,
            "color": [16, 185, 129],
            "label": f"Start: {origin}",
            "title": f"Origin: {origin}",
            "detail": f"Traveling to {destination} (~{distance_km:,.0f} km)",
        }]
        if map_mode == "From → To":
            hub_rows.append({
                "lat": d_lat,
                "lon": d_lon,
                "color": [99, 102, 241],
                "label": f"Destination: {destination}",
                "title": f"Destination: {destination}",
                "detail": f"{len(stops)} scheduled stop(s)",
            })
        hub_df = pd.DataFrame(hub_rows)
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                id="origin_dest_hubs",
                data=hub_df,
                get_position="[lon, lat]",
                get_fill_color="color",
                get_line_color=[255, 255, 255],
                line_width_min_pixels=2,
                stroked=True,
                get_radius=600,
                radius_min_pixels=8,
                radius_max_pixels=18,
                pickable=True,
            )
        )
        layers.append(
            pdk.Layer(
                "TextLayer",
                id="origin_dest_labels",
                data=hub_df,
                get_position="[lon, lat]",
                get_text="label",
                get_size=13,
                get_color=[255, 255, 255],
                background=True,
                get_background_color=[15, 23, 42, 210],
                background_padding=[5, 3],
                get_pixel_offset=[0, -24],
            )
        )
        view_lats.extend([o_lat, d_lat])
        view_lons.extend([o_lon, d_lon])

    if show_places:
        # Unscheduled places first (underneath scheduled pins)
        if day_filter == "All Days" and ranked_df is not None and not ranked_df.empty:
            sched_names = {s["name"] for s in stops}
            unsched = ranked_df[~ranked_df["name"].isin(sched_names)]
            if not unsched.empty:
                un_df = pd.DataFrame([
                    {
                        "lat": float(r["lat"]),
                        "lon": float(r["lon"]),
                        "title": f"Other place: {r['name']}",
                        "detail": f"{r['activity_type']} | Rs {r['entry_cost']:.0f} | Not in itinerary",
                    }
                    for _, r in unsched.iterrows()
                ])
                layers.append(
                    pdk.Layer(
                        "ScatterplotLayer",
                        id="unscheduled_places",
                        data=un_df,
                        get_position="[lon, lat]",
                        get_fill_color=[100, 116, 139, 175],
                        get_line_color=[226, 232, 240],
                        line_width_min_pixels=1,
                        stroked=True,
                        get_radius=220,
                        radius_min_pixels=5,
                        radius_max_pixels=10,
                        pickable=True,
                    )
                )
                view_lats.extend(un_df["lat"].tolist())
                view_lons.extend(un_df["lon"].tolist())

        if legs:
            legs_df = pd.DataFrame(legs)
            layers.append(
                pdk.Layer(
                    "PathLayer",
                    id="itinerary_paths",
                    data=legs_df,
                    get_path="path",
                    get_color="color",
                    get_width=4,
                    width_min_pixels=3,
                    pickable=True,
                )
            )

        if stops:
            stops_df = pd.DataFrame(stops)
            layers.append(
                pdk.Layer(
                    "ScatterplotLayer",
                    id="scheduled_pins",
                    data=stops_df,
                    get_position="[plot_lon, plot_lat]",
                    get_fill_color="color",
                    get_line_color=[255, 255, 255],
                    line_width_min_pixels=2,
                    stroked=True,
                    get_radius=320,
                    radius_min_pixels=11,
                    radius_max_pixels=18,
                    pickable=True,
                )
            )
            layers.append(
                pdk.Layer(
                    "TextLayer",
                    id="scheduled_pin_numbers",
                    data=stops_df,
                    get_position="[plot_lon, plot_lat]",
                    get_text="pin_text",
                    get_size=12,
                    get_color=[255, 255, 255],
                    get_text_anchor="'middle'",
                    get_alignment_baseline="'center'",
                )
            )
            layers.append(
                pdk.Layer(
                    "TextLayer",
                    id="scheduled_pin_labels",
                    data=stops_df,
                    get_position="[plot_lon, plot_lat]",
                    get_text="label",
                    get_size=12,
                    get_color=[255, 255, 255],
                    background=True,
                    get_background_color=[15, 23, 42, 200],
                    background_padding=[4, 2],
                    get_pixel_offset=[0, -24],
                )
            )
            view_lats.extend(stops_df["plot_lat"].tolist())
            view_lons.extend(stops_df["plot_lon"].tolist())

    if not view_lats and dest_coords:
        view_lats.append(dest_coords[0])
        view_lons.append(dest_coords[1])

    pitch = 26 if map_mode == "From → To" else 0
    view_state = compute_view_state(view_lats, view_lons, pitch=pitch)
    return pdk.Deck(
        map_style=None,
        initial_view_state=view_state,
        layers=layers,
        tooltip={"html": "<b>{title}</b><br/>{detail}"},
    )


def build_route_guide_df(
    origin: str,
    destination: str,
    distance_km: float,
    transport: str,
    transport_cost: float,
    itinerary: list[dict],
    day_filter: str = "All Days",
) -> pd.DataFrame:
    """Build a structured Where -> Where route table for the selected trip."""
    rows = []
    if origin.strip() and day_filter == "All Days":
        rows.append({
            "Stage": "Long-distance",
            "From": origin.strip(),
            "To": destination,
            "Time / Mode": transport.title(),
            "Distance (km)": round(float(distance_km), 1),
            "Details": f"Round-trip transport: Rs {transport_cost:,.0f}",
        })

    for day_obj in itinerary:
        d = int(day_obj["day"])
        if day_filter != "All Days" and day_filter != f"Day {d}":
            continue
        day_stops = day_obj.get("stops", [])
        prev_visit = None
        pending_km = 0.0
        for s in day_stops:
            if s.get("kind") == "travel":
                pending_km = float(s.get("distance_km", 0.0))
            elif s.get("kind") == "visit":
                seq = s.get("seq", "")
                from_label = f"#{prev_visit.get('seq', '')} {prev_visit['what']}" if prev_visit else f"{destination} (Day {d} start)"
                to_label = f"#{seq} {s['what']}"
                rows.append({
                    "Stage": f"Day {d}",
                    "From": from_label,
                    "To": to_label,
                    "Time / Mode": f"{s['start']}–{s['end']}",
                    "Distance (km)": round(pending_km, 1) if prev_visit else 0.0,
                    "Details": f"{s.get('activity', 'visit')} | {'Rs ' + str(int(s['cost'])) if s.get('cost') else 'Free'}",
                })
                prev_visit = s
                pending_km = 0.0
    return pd.DataFrame(rows)


def build_google_maps_url(
    origin: str,
    destination: str,
    itinerary: list[dict],
    day_filter: str = "All Days",
) -> str | None:
    """Create a Google Maps multi-stop directions link for the scheduled stops."""
    stops, _ = extract_route_stops_and_legs(itinerary)
    if day_filter != "All Days":
        try:
            d = int(day_filter.replace("Day", "").strip())
            stops = [s for s in stops if s["day"] == d]
        except ValueError:
            pass
    if not stops:
        if origin.strip() and destination.strip():
            return (
                "https://www.google.com/maps/dir/?api=1&"
                + urllib.parse.urlencode({"origin": origin.strip(), "destination": destination.strip()})
            )
        return None
    coords = [f"{s['lat']},{s['lon']}" for s in stops[:10]]
    if len(coords) == 1:
        params = {"destination": coords[0]}
        if origin.strip():
            params["origin"] = origin.strip()
        return "https://www.google.com/maps/dir/?api=1&" + urllib.parse.urlencode(params)
    params = {
        "origin": coords[0],
        "destination": coords[-1],
    }
    if len(coords) > 2:
        params["waypoints"] = "|".join(coords[1:-1])
    return "https://www.google.com/maps/dir/?api=1&" + urllib.parse.urlencode(params)


def build_draft_preview_deck(
    draft_df: pd.DataFrame,
    center_lat: float | None = None,
    center_lon: float | None = None,
) -> pdk.Deck | None:
    """Build a PyDeck preview map for draft attractions in the Create Destination tab."""
    pts = []
    lats, lons = [], []
    if draft_df is not None and not draft_df.empty:
        for idx, (_, row) in enumerate(draft_df.iterrows(), start=1):
            try:
                lat, lon = float(row["lat"]), float(row["lon"])
            except (TypeError, ValueError):
                continue
            if pd.isna(lat) or pd.isna(lon):
                continue
            pts.append({
                "lat": lat,
                "lon": lon,
                "seq": str(idx),
                "label": f"{idx}. {row.get('name', 'Place')}",
                "title": f"#{idx} {row.get('name', 'Place')}",
                "detail": f"{row.get('activity_type', 'sightseeing')} | Rs {row.get('entry_cost', 0)}",
                "color": [99, 102, 241],
            })
            lats.append(lat)
            lons.append(lon)

    if not pts and (center_lat is None or center_lon is None):
        return None

    layers = []
    if len(pts) > 1:
        path_df = pd.DataFrame([{
            "path": [[p["lon"], p["lat"]] for p in pts],
            "title": "Draft route order",
            "detail": f"{len(pts)} place(s)",
        }])
        layers.append(
            pdk.Layer(
                "PathLayer",
                id="draft_path",
                data=path_df,
                get_path="path",
                get_color=[99, 102, 241, 200],
                get_width=3,
                width_min_pixels=2,
            )
        )
    if pts:
        pts_df = pd.DataFrame(pts)
        layers.extend([
            pdk.Layer(
                "ScatterplotLayer",
                id="draft_pins",
                data=pts_df,
                get_position="[lon, lat]",
                get_fill_color="color",
                get_line_color=[255, 255, 255],
                line_width_min_pixels=2,
                stroked=True,
                get_radius=300,
                radius_min_pixels=9,
                radius_max_pixels=16,
                pickable=True,
            ),
            pdk.Layer(
                "TextLayer",
                id="draft_labels",
                data=pts_df,
                get_position="[lon, lat]",
                get_text="label",
                get_size=12,
                get_color=[255, 255, 255],
                background=True,
                get_background_color=[15, 23, 42, 200],
                background_padding=[4, 2],
                get_pixel_offset=[0, -20],
            ),
        ])
    elif center_lat is not None and center_lon is not None:
        c_df = pd.DataFrame([{
            "lat": float(center_lat),
            "lon": float(center_lon),
            "title": "Destination center",
            "detail": f"{float(center_lat):.4f}, {float(center_lon):.4f}",
        }])
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                id="draft_center",
                data=c_df,
                get_position="[lon, lat]",
                get_fill_color=[16, 185, 129],
                get_line_color=[255, 255, 255],
                line_width_min_pixels=2,
                stroked=True,
                get_radius=450,
                radius_min_pixels=10,
                radius_max_pixels=16,
                pickable=True,
            )
        )
        lats.append(float(center_lat))
        lons.append(float(center_lon))

    return pdk.Deck(
        map_style=None,
        initial_view_state=compute_view_state(lats, lons, default_zoom=11.5),
        layers=layers,
        tooltip={"html": "<b>{title}</b><br/>{detail}"},
    )
