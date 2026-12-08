"""TripWise AI dashboard with User Authentication, Route Map & Destination Builder.
Run:  streamlit run app.py
"""
import difflib
import math

import pandas as pd
import streamlit as st

from tripwise.auth import register_user, authenticate_user
from tripwise.config import INTERESTS, EXTRA_CITIES
from tripwise.db import (
    load_attractions,
    import_attractions,
    reset_attractions,
    save_trip,
    list_trips,
    set_meta,
    save_custom_destination,
    delete_destination,
    save_geocode,
    load_geocode_cache,
    REQUIRED_COLS,
)
from tripwise.fetcher import fetch_destination, geocode, FetchError
from tripwise.itinerary import resolve_city_coords, travel_distance_km
from tripwise.maps import (
    build_route_deck,
    build_route_guide_df,
    build_google_maps_url,
    build_draft_preview_deck,
)
from tripwise.planner import plan_trip

st.set_page_config(page_title="TripWise AI", page_icon="🧭", layout="wide")

# ---------------------------------------------------------------------------
# Session & Authentication State
# ---------------------------------------------------------------------------
if "user" not in st.session_state:
    st.session_state["user"] = None

# ---------------------------------------------------------------------------
# VIEW 1: LOGIN / REGISTER PAGE (START APPLICATION -> AUTHENTICATION)
# ---------------------------------------------------------------------------
if st.session_state["user"] is None:

    # ── Inject custom CSS for the login page ──
    st.markdown("""
    <style>
    /* ── Hide default Streamlit chrome on login page ── */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}

    /* ── Hero banner ── */
    .tw-hero {
        text-align: center;
        padding: 2rem 1rem 1.2rem;
        background: linear-gradient(135deg, #1e293b 0%, #0f172a 100%);
        border-radius: 16px;
        margin-bottom: 1.5rem;
        border: 1px solid #334155;
    }
    .tw-hero h1 {
        font-size: 2.4rem;
        font-weight: 800;
        background: linear-gradient(135deg, #c7d2fe, #818cf8, #6366f1);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        background-clip: text;
        margin: 0 0 0.4rem;
        letter-spacing: -1px;
    }
    .tw-hero p {
        color: #94a3b8;
        font-size: 1rem;
        margin: 0;
    }
    .tw-hero .tw-emoji {
        font-size: 3.5rem;
        display: block;
        margin-bottom: 0.5rem;
    }

    /* ── Progress steps ── */
    .tw-steps {
        display: flex;
        justify-content: center;
        align-items: center;
        gap: 0;
        margin: 1rem auto 1.5rem;
        max-width: 480px;
    }
    .tw-step {
        display: flex;
        flex-direction: column;
        align-items: center;
        flex: 1;
        position: relative;
    }
    .tw-step::after {
        content: '';
        position: absolute;
        top: 15px;
        left: 50%;
        width: 100%;
        height: 2px;
        background: #334155;
        z-index: 0;
    }
    .tw-step:last-child::after { display: none; }
    .tw-step-dot {
        width: 32px; height: 32px;
        border-radius: 50%;
        border: 2px solid #334155;
        background: #1e293b;
        display: flex; align-items: center; justify-content: center;
        font-size: 13px; font-weight: 700; color: #64748b;
        z-index: 1; position: relative;
    }
    .tw-step.done .tw-step-dot  { background: #10b981; border-color: #10b981; color: #fff; }
    .tw-step.active .tw-step-dot { background: #6366f1; border-color: #6366f1; color: #fff; }
    .tw-step-label { font-size: 11px; color: #64748b; margin-top: 5px; text-align: center; line-height: 1.3; }

    </style>
    """, unsafe_allow_html=True)

    # ── Hero ──
    st.markdown("""
    <div class="tw-hero">
        <span class="tw-emoji">🧭</span>
        <h1>TripWise AI</h1>
        <p>Your intelligent travel companion — destination discovery, budget planning &amp; day-by-day itineraries in seconds.</p>
    </div>
    """, unsafe_allow_html=True)

    # ── Progress steps ──
    st.markdown("""
    <div class="tw-steps">
        <div class="tw-step done">
            <div class="tw-step-dot">✓</div>
            <div class="tw-step-label">Start<br>Application</div>
        </div>
        <div class="tw-step active">
            <div class="tw-step-dot">2</div>
            <div class="tw-step-label">Login /<br>Register</div>
        </div>
        <div class="tw-step">
            <div class="tw-step-dot">3</div>
            <div class="tw-step-label">Authenticate</div>
        </div>
        <div class="tw-step">
            <div class="tw-step-dot">🧭</div>
            <div class="tw-step-label">Dashboard</div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    _, col_auth, _ = st.columns([1, 1.4, 1])

    # ── LEFT: Auth form ──
    with col_auth:
        st.subheader("🔐 Account Access")
        auth_mode = st.radio(
            "Select Account Option",
            ["👤 Existing User (Login)", "✨ New User (Create Account)"],
            horizontal=True,
            label_visibility="collapsed"
        )

        if "Existing" in auth_mode:
            st.markdown("##### 👤 Existing User Login")
            with st.form("login_form"):
                username = st.text_input("Username", placeholder="e.g. traveler_bob")
                password = st.text_input("Password", type="password", placeholder="Enter your password")
                submitted = st.form_submit_button("🚀 Login to Dashboard", width="stretch", type="primary")

                if submitted:
                    if not username.strip() or not password:
                        st.error("⚠️ Please provide both username and password.")
                    else:
                        ok, res = authenticate_user(username, password)
                        if ok:
                            st.session_state["user"] = res
                            st.success(f"✅ Welcome back, **{res['full_name']}**! Redirecting…")
                            st.rerun()
                        else:
                            st.error(f"❌ {res}")

        else:
            st.markdown("##### ✨ New User Registration")
            with st.form("register_form"):
                reg_name     = st.text_input("Full Name", placeholder="e.g. Bob Explorer")
                reg_username = st.text_input("Choose Username", placeholder="e.g. traveler_bob  (min 3 chars)")
                reg_password = st.text_input("Choose Password", type="password", placeholder="min 4 characters")
                reg_confirm  = st.text_input("Confirm Password", type="password", placeholder="Re-type password")
                reg_submitted = st.form_submit_button("🎉 Create Account", width="stretch", type="primary")

                if reg_submitted:
                    if not reg_username.strip():
                        st.error("⚠️ Username is required.")
                    elif len(reg_username.strip()) < 3:
                        st.error("⚠️ Username must be at least 3 characters.")
                    elif not reg_password or len(reg_password) < 4:
                        st.error("⚠️ Password must be at least 4 characters.")
                    elif reg_password != reg_confirm:
                        st.error("❌ Passwords do not match!")
                    else:
                        ok, msg = register_user(reg_username, reg_password, reg_name)
                        if ok:
                            st.success(f"✅ {msg}")
                            st.info("🔑 Account stored in database! Switch to **'Existing User (Login)'** to sign in.")
                        else:
                            st.error(f"❌ {msg}")

        st.divider()
        if st.button("⚡ Continue as Guest (Demo Login)", width="stretch"):
            st.session_state["user"] = {"id": 0, "username": "guest", "full_name": "Guest Traveler"}
            st.rerun()

    # Stop rendering further until user is authenticated
    st.stop()


# ---------------------------------------------------------------------------
# VIEW 2: TRIPWISE DASHBOARD (AUTHENTICATED)
# ---------------------------------------------------------------------------
current_user = st.session_state["user"]

DRAFT_COLS = ["name", "tags", "activity_type", "entry_cost", "rating", "visit_hours", "lat", "lon"]


def _empty_draft_df() -> pd.DataFrame:
    return pd.DataFrame(columns=DRAFT_COLS)


# Initialize dashboard session state once
st.session_state.setdefault("_pending_updates", {})
for _k, _v in st.session_state["_pending_updates"].items():
    st.session_state[_k] = _v
st.session_state["_pending_updates"] = {}

st.session_state.setdefault("trip_origin", "Bengaluru")
st.session_state.setdefault("trip_destination", "Goa")
st.session_state.setdefault("distance_auto", True)
st.session_state.setdefault("distance_km", 580)
st.session_state.setdefault("cd_name", "")
st.session_state.setdefault("cd_mult", 1.0)
st.session_state.setdefault("cd_center_lat", 0.0)
st.session_state.setdefault("cd_center_lon", 0.0)
st.session_state.setdefault("cd_draft_df", _empty_draft_df())
st.session_state.setdefault("cd_feedback", None)


def _mark_auto_distance() -> None:
    st.session_state["distance_auto"] = True


def _on_manual_distance() -> None:
    st.session_state["distance_auto"] = False


def _swap_origin_dest() -> None:
    o = st.session_state.get("trip_origin", "")
    d = st.session_state.get("trip_destination", "")
    st.session_state["trip_origin"] = d
    st.session_state["trip_destination"] = o
    st.session_state["distance_auto"] = True


# Load attractions and geocode cache from SQLite
df = load_attractions()
geo_cache = load_geocode_cache()

known_dests = sorted(df["destination"].unique())
cur_dest_val = (st.session_state.get("trip_destination") or "").strip()
dest_options = sorted(set(known_dests) | ({cur_dest_val} if cur_dest_val else set()))

cur_orig_val = (st.session_state.get("trip_origin") or "").strip()
origin_options = sorted(
    set(known_dests) | set(EXTRA_CITIES) | set(geo_cache) | ({cur_orig_val} if cur_orig_val else set())
)

# Auto-sync distance BEFORE rendering the distance_km widget
_orig_res = resolve_city_coords(cur_orig_val, df, geo_cache)
_dest_res = resolve_city_coords(cur_dest_val, df, geo_cache)
if st.session_state["distance_auto"] and _orig_res and _dest_res:
    st.session_state["distance_km"] = int(
        travel_distance_km(_orig_res[1][0], _orig_res[1][1], _dest_res[1][0], _dest_res[1][1])
    )

# Top header with user profile & logout
top_left, top_right = st.columns([4, 1.2])
with top_left:
    st.title("🧭 TripWise AI Dashboard")
    st.caption("Intelligent personalized travel planner: recommend, budget-check, schedule & route map.")
with top_right:
    st.markdown(f"👤 **{current_user['full_name']}** (`@{current_user['username']}`)")
    if st.button("🚪 Logout", key="logout_top", type="secondary"):
        st.session_state["user"] = None
        st.rerun()

with st.sidebar:
    st.markdown(f"### 👤 Profile: **@{current_user['username']}**")
    if st.button("🚪 Logout", key="logout_sidebar", width="stretch"):
        st.session_state["user"] = None
        st.rerun()

    st.divider()

    with st.expander("Add your own attractions (CSV)"):
        st.caption(
            "Required columns: "
            + ", ".join(REQUIRED_COLS)
            + ". tags = interests separated by | (nature, adventure, history, beaches, shopping, food, culture)."
        )
        up = st.file_uploader("CSV file", type="csv")
        mode = st.radio("Save as", ["Add / update", "Replace all data"])
        if st.button("Store in database") and up is not None:
            try:
                n, warns = import_attractions(pd.read_csv(up), "replace" if mode.startswith("Replace") else "merge")
                st.success(f"Saved. Database now has {n} attractions.")
                for w in warns:
                    st.warning(w)
            except ValueError as e:
                st.error(str(e))
        if st.button("Reset to bundled data"):
            reset_attractions()
            st.success("Restored the original dataset.")

    st.header("Your trip")

    st.selectbox(
        "From (starting place)",
        options=origin_options,
        key="trip_origin",
        accept_new_options=True,
        placeholder="Pick or type starting city...",
        on_change=_mark_auto_distance,
    )

    btn_col1, btn_col2 = st.columns(2)
    with btn_col1:
        st.button(
            "Swap",
            icon=":material/swap_vert:",
            width="stretch",
            on_click=_swap_origin_dest,
            help="Swap From and To places",
        )
    with btn_col2:
        if st.button("Locate From", icon=":material/my_location:", width="stretch", help="Find From city online"):
            if cur_orig_val:
                try:
                    g = geocode(cur_orig_val)
                    save_geocode(cur_orig_val, g["lat"], g["lon"])
                    st.session_state["distance_auto"] = True
                    st.toast(f"Located {cur_orig_val} ({g['lat']:.3f}, {g['lon']:.3f})")
                    st.rerun()
                except FetchError as e:
                    st.error(str(e))

    typed = st.selectbox(
        "To (destination)",
        options=dest_options,
        key="trip_destination",
        accept_new_options=True,
        placeholder="Pick or type a destination...",
        on_change=_mark_auto_distance,
    ) or ""

    # Route summary badge in sidebar
    if cur_orig_val and typed:
        if _orig_res and _dest_res:
            est_km = travel_distance_km(_orig_res[1][0], _orig_res[1][1], _dest_res[1][0], _dest_res[1][1])
            st.caption(f"Route: **{_orig_res[0]}** -> **{typed}** (~{est_km:,} km)")
        elif not _orig_res:
            st.caption(f"Click **Locate From** to auto-calculate distance from '{cur_orig_val}'.")

    budget = st.number_input("Total budget (Rs)", 2000, 1_000_000, 25000, step=1000)
    days = st.slider("Number of days", 1, 7, 3)
    people = st.slider("Number of people", 1, 10, 2)
    stay = st.selectbox("Accommodation", ["budget", "standard", "luxury"], index=1)
    transport = st.selectbox("Travel to destination", ["bus", "train", "car", "flight"], index=1)
    local = st.selectbox("Local travel", ["cab", "public"])
    distance = st.number_input(
        "One-way distance from home (km)",
        10,
        20000,
        step=10,
        key="distance_km",
        on_change=_on_manual_distance,
    )
    if not st.session_state["distance_auto"] and _orig_res and _dest_res:
        st.button(
            "Recalculate from route",
            icon=":material/refresh:",
            width="stretch",
            on_click=_mark_auto_distance,
        )
    interests = st.multiselect("Interests", INTERESTS, default=["nature", "adventure", "beaches"])

# Resolve typed destination against SQLite DB (or try online lookup)
lookup = {k.casefold(): k for k in known_dests}
q = typed.strip().casefold()
close = [lookup[q]] if q in lookup else difflib.get_close_matches(q, list(lookup), n=1, cutoff=0.8)
close = close or [k for k in lookup if len(q) >= 4 and (q in k or k in q)][:1]

destination = None
r = None

if close:
    destination = lookup[close[0].casefold()] if close[0].casefold() in lookup else close[0]
    if destination.casefold() != q and q:
        st.info(f"Showing results for **{destination}**.")
elif typed.strip():
    try:
        with st.spinner(f"Looking up '{typed}' online and saving it to the database..."):
            info = fetch_destination(typed)
            import_attractions(info["df"], "merge")
            set_meta(info["name"], info["country"], info["multiplier"])
        st.success(
            f"Added {len(info['df'])} attractions for {info['name']} to the database "
            "(from OpenStreetMap; ratings and fees are estimates)."
        )
        df = load_attractions()
        destination = info["name"]
    except FetchError as e:
        st.warning(
            f"{e} You can create **{typed.strip()}** manually in the **Create Destination** tab below!"
        )
        if not st.session_state["cd_name"]:
            st.session_state["cd_name"] = typed.strip().title()
else:
    st.info("Select a destination in the sidebar or create a new one in the **Create Destination** tab.")

if destination:
    r = plan_trip(
        df,
        destination,
        budget,
        days,
        people,
        interests,
        stay,
        transport,
        local,
        distance,
        origin=cur_orig_val,
    )
    b = r["breakdown"]

    # Dashboard Metrics & Actions
    c1, c2, c3 = st.columns(3)
    c1.metric("Estimated total", f"Rs {b['TOTAL']:,.0f}")
    c2.metric("Budget", f"Rs {budget:,.0f}")
    c3.metric("Remaining", f"Rs {budget - b['TOTAL']:,.0f}")

    save_col1, _ = st.columns([1.4, 3.6])
    with save_col1:
        if st.button("💾 Save this plan to DB", type="primary", width="stretch"):
            tid = save_trip(
                {
                    "origin": cur_orig_val,
                    "destination": destination,
                    "budget": budget,
                    "days": days,
                    "people": people,
                    "interests": interests,
                },
                r,
                username=current_user["username"],
            )
            st.toast(f"Plan #{tid} saved for @{current_user['username']}!")

    if r["alerts"]:
        for a in r["alerts"]:
            st.warning(a)
        for c in r["changes"]:
            st.info(c)
        if r["fits"]:
            st.success("After the changes above, the plan fits your budget.")
    else:
        st.success("Plan fits within your budget.")

# ---------------------------------------------------------------------------
# CORE DASHBOARD MODULES + ROUTE MAP + CREATE DESTINATION
# ---------------------------------------------------------------------------
st.markdown("### 📊 TripWise Modules")

tab_itin, tab_map, tab_budget, tab_rec, tab_create = st.tabs([
    "📅 Itinerary Generator",
    "🗺️ Route Map",
    "💰 Budget Planner",
    "🎯 Destination Recommender",
    "➕ Create Destination",
])

with tab_itin:
    st.subheader("Day-wise itinerary generator")
    if r is None:
        st.info("Choose a destination in the sidebar or create one in the **➕ Create Destination** tab.")
    else:
        for day in r["itinerary"]:
            visits = [s for s in day["stops"] if s["kind"] == "visit"]
            day_km = sum(float(s.get("distance_km", 0.0)) for s in day["stops"] if s["kind"] == "travel")
            summary = f" — {len(visits)} place(s)" + (f", {day_km:.1f} km" if day_km > 0 else "")
            with st.expander(f"Day {day['day']}{summary}", expanded=True):
                if not day["stops"]:
                    st.write("Free day / rest.")
                for s in day["stops"]:
                    icon = {"visit": "📍", "travel": "🚗", "meal": "🍽️"}[s["kind"]]
                    prefix = f"**#{s['seq']}** " if s["kind"] == "visit" and "seq" in s else ""
                    extra = f" (Rs {s['cost']:.0f} pp)" if s["kind"] == "visit" and s["cost"] else ""
                    st.write(f"`{s['start']}-{s['end']}`  {icon} {prefix}{s['what']}{extra}")
        if r["unscheduled"]:
            st.caption("Could not fit: " + ", ".join(r["unscheduled"]))

with tab_map:
    st.subheader("Where to where — trip & places route map")
    if r is None:
        st.info("Choose a destination in the sidebar or create one in **➕ Create Destination** to view its route map.")
    else:
        orig_res_map = resolve_city_coords(cur_orig_val, df, geo_cache)
        dest_res_map = resolve_city_coords(destination, df, geo_cache)
        origin_coords_tuple = orig_res_map[1] if orig_res_map else None
        dest_coords_tuple = dest_res_map[1] if dest_res_map else None

        active_days = [f"Day {d['day']}" for d in r["itinerary"] if any(s["kind"] == "visit" for s in d["stops"])]
        ctrl_col1, ctrl_col2 = st.columns([1.4, 1.6])
        with ctrl_col1:
            map_mode = st.segmented_control(
                "Map view",
                ["Places Route", "From → To", "Full Journey"],
                default="Places Route",
                key="route_map_mode",
            ) or "Places Route"
        with ctrl_col2:
            day_filter = st.segmented_control(
                "Filter day",
                ["All Days", *active_days],
                default="All Days",
                key="route_map_day",
            ) or "All Days"

        if cur_orig_val:
            st.caption(
                f"Journey: **{cur_orig_val}** -> **{destination}** (~{distance:,.0f} km via {r['trip'].transport}) "
                "| Colored pins show numbered visit order by day; grey pins show other attractions in the database."
            )
        else:
            st.caption(
                f"Destination: **{destination}** | Enter a **From (starting place)** in the sidebar to also plot "
                "your home-to-destination route."
            )

        if map_mode in ("From → To", "Full Journey") and not origin_coords_tuple:
            st.warning(
                f"Coordinates for '{cur_orig_val or 'From'}' aren't resolved yet. "
                "Pick a city in **From (starting place)** or click **Locate From** in the sidebar."
            )

        deck = build_route_deck(
            destination=destination,
            origin=cur_orig_val,
            origin_coords=origin_coords_tuple,
            dest_coords=dest_coords_tuple,
            itinerary=r["itinerary"],
            ranked_df=r["ranked"],
            distance_km=distance,
            transport=r["trip"].transport,
            map_mode=map_mode,
            day_filter=day_filter,
        )
        st.pydeck_chart(
            deck,
            height=500,
            alt=f"Interactive route map for {cur_orig_val or 'trip'} to {destination}",
        )

        guide_df = build_route_guide_df(
            origin=cur_orig_val,
            destination=destination,
            distance_km=distance,
            transport=r["trip"].transport,
            transport_cost=r["breakdown"]["Transport (round trip)"],
            itinerary=r["itinerary"],
            day_filter=day_filter,
        )
        if not guide_df.empty:
            st.markdown("**Step-by-step Where -> Where route guide**")
            st.dataframe(
                guide_df,
                hide_index=True,
                width="stretch",
                alt="Step-by-step route from starting point through scheduled stops",
            )
        gmaps_url = build_google_maps_url(cur_orig_val, destination, r["itinerary"], day_filter)
        if gmaps_url:
            st.link_button(
                "Open turn-by-turn route in Google Maps",
                gmaps_url,
                icon=":material/directions:",
            )

with tab_budget:
    st.subheader("Budget planner & breakdown")
    if r is None:
        st.info("Choose a destination in the sidebar to see its budget breakdown.")
    else:
        b_left, b_right = st.columns([2, 1])
        with b_left:
            parts = pd.Series({k: v for k, v in b.items() if k != "TOTAL"})
            st.bar_chart(parts, alt="Trip cost breakdown by category")
        with b_right:
            st.dataframe(
                parts.rename("Rs").round(0).astype(int),
                width="stretch",
                alt="Trip cost breakdown table in INR",
            )

with tab_rec:
    st.subheader("Destination recommender (cosine similarity)")
    if r is None:
        st.info("Choose a destination in the sidebar to view ranked attractions.")
    else:
        st.dataframe(
            r["ranked"][["name", "tags", "activity_type", "entry_cost", "rating", "visit_hours", "score"]],
            column_config={
                "name": "Place",
                "tags": "Tags",
                "activity_type": "Activity type",
                "entry_cost": st.column_config.NumberColumn("Entry cost (Rs)", format="Rs %d"),
                "rating": st.column_config.NumberColumn("Rating", format="%.1f"),
                "visit_hours": st.column_config.NumberColumn("Hours", format="%.1f h"),
                "score": st.column_config.NumberColumn("Match score", format="%.3f"),
            },
            hide_index=True,
            width="stretch",
            alt="Attractions ranked by cosine similarity to user interests and budget",
        )

with tab_create:
    st.subheader("Create new destination & places")
    st.caption(
        "Create any destination, add its attractions and coordinates, and save directly to the SQLite database (`data/tripwise.db`)."
    )

    if st.session_state.get("cd_feedback"):
        kind, msg = st.session_state.pop("cd_feedback")
        getattr(st, kind)(msg)

    left_b, right_b = st.columns([1.15, 1.0])

    with left_b:
        with st.container(border=True):
            st.markdown("**1. Destination details**")
            d_col1, d_col2 = st.columns([1.3, 1.0])
            with d_col1:
                st.text_input(
                    "Destination name",
                    key="cd_name",
                    placeholder="e.g. Kodaikanal, Sakleshpur",
                )
            with d_col2:
                st.selectbox(
                    "Cost level multiplier",
                    [0.8, 1.0, 1.2, 1.4, 1.6, 2.5, 3.0, 4.0],
                    key="cd_mult",
                    format_func=lambda x: f"{x:.1f}x" + (" (Standard)" if x == 1.0 else ""),
                )

            c_col1, c_col2 = st.columns(2)
            with c_col1:
                st.number_input("City center latitude", -90.0, 90.0, step=0.001, format="%.5f", key="cd_center_lat")
            with c_col2:
                st.number_input("City center longitude", -180.0, 180.0, step=0.001, format="%.5f", key="cd_center_lon")

            with st.container(horizontal=True):
                if st.button("Locate city online", icon=":material/my_location:"):
                    cname = st.session_state["cd_name"].strip()
                    if not cname:
                        st.error("Enter a destination name first.")
                    else:
                        try:
                            g = geocode(cname)
                            mult_choices = [0.8, 1.0, 1.2, 1.4, 1.6, 2.5, 3.0, 4.0]
                            st.session_state["_pending_updates"].update({
                                "cd_center_lat": round(g["lat"], 5),
                                "cd_center_lon": round(g["lon"], 5),
                                "cd_mult": min(mult_choices, key=lambda x: abs(x - g["multiplier"])),
                            })
                            st.session_state["cd_feedback"] = (
                                "success",
                                f"Located {cname} at {g['lat']:.4f}, {g['lon']:.4f}.",
                            )
                            st.rerun()
                        except FetchError as e:
                            st.error(str(e))

                if st.button("Auto-fetch places (OSM)", icon=":material/travel_explore:"):
                    cname = st.session_state["cd_name"].strip()
                    if not cname:
                        st.error("Enter a destination name first.")
                    else:
                        try:
                            with st.spinner(f"Fetching places near {cname}..."):
                                info = fetch_destination(cname)
                            fetched_df = info["df"][DRAFT_COLS].copy()
                            cur_draft = st.session_state["cd_draft_df"]
                            combined = (
                                pd.concat([cur_draft, fetched_df], ignore_index=True)
                                .drop_duplicates(subset=["name"], keep="first")
                                .reset_index(drop=True)
                            )
                            st.session_state["cd_draft_df"] = combined
                            if len(fetched_df):
                                st.session_state["_pending_updates"].update({
                                    "cd_center_lat": float(fetched_df["lat"].mean()),
                                    "cd_center_lon": float(fetched_df["lon"].mean()),
                                })
                            st.session_state["cd_feedback"] = (
                                "success",
                                f"Loaded {len(fetched_df)} places near {info['name']}. Edit or save below!",
                            )
                            st.rerun()
                        except FetchError as e:
                            st.warning(f"{e} You can still add places manually below.")

                if st.button("Clear draft", icon=":material/delete_sweep:"):
                    st.session_state["cd_draft_df"] = _empty_draft_df()
                    st.session_state["_pending_updates"].update({
                        "cd_center_lat": 0.0,
                        "cd_center_lon": 0.0,
                    })
                    st.rerun()

            with st.container(horizontal=True, vertical_alignment="bottom"):
                existing_pick = st.selectbox(
                    "Or load existing destination to add/edit places",
                    known_dests,
                    index=known_dests.index(destination) if destination in known_dests else 0,
                    key="cd_load_pick",
                )
                if st.button("Load places", icon=":material/folder_open:"):
                    sub = df[df["destination"] == existing_pick][DRAFT_COLS].reset_index(drop=True)
                    st.session_state["cd_draft_df"] = sub
                    updates = {"cd_name": existing_pick}
                    if not sub.empty:
                        updates["cd_center_lat"] = float(sub["lat"].mean())
                        updates["cd_center_lon"] = float(sub["lon"].mean())
                    st.session_state["_pending_updates"].update(updates)
                    st.session_state["cd_feedback"] = (
                        "info",
                        f"Loaded {len(sub)} places from {existing_pick}.",
                    )
                    st.rerun()

        with st.form("add_place_form", clear_on_submit=True):
            st.markdown("**2. Add a place / attraction**")
            p_col1, p_col2 = st.columns([1.3, 1.0])
            with p_col1:
                p_name = st.text_input("Place name", placeholder="e.g. Coaker's Walk")
            with p_col2:
                p_type = st.selectbox(
                    "Activity type",
                    [
                        "sightseeing", "leisure", "trekking", "boat trip", "water sports",
                        "food tour", "shopping", "museum", "wildlife", "guided tour", "heritage walk", "safari",
                    ],
                    accept_new_options=True,
                )

            m_col1, m_col2, m_col3 = st.columns(3)
            with m_col1:
                p_cost = st.number_input("Entry cost (Rs)", 0.0, 50000.0, 0.0, step=50.0)
            with m_col2:
                p_rating = st.number_input("Rating (1-5)", 1.0, 5.0, 4.5, step=0.1)
            with m_col3:
                p_hours = st.number_input("Visit hours", 0.5, 12.0, 2.0, step=0.5)

            p_tags = st.pills(
                "Interests / tags",
                INTERESTS,
                selection_mode="multi",
                default=["nature", "culture"],
            )

            g_col1, g_col2 = st.columns(2)
            with g_col1:
                p_lat = st.number_input("Latitude (0 = auto)", -90.0, 90.0, 0.0, step=0.001, format="%.5f")
            with g_col2:
                p_lon = st.number_input("Longitude (0 = auto)", -180.0, 180.0, 0.0, step=0.001, format="%.5f")
            auto_geo_place = st.checkbox("Auto-locate coordinates online if left 0", value=True)

            add_submitted = st.form_submit_button("Add place to draft", icon=":material/add_location:", type="secondary")
            if add_submitted:
                pname = (p_name or "").strip()
                if not pname:
                    st.error("Please enter a place name.")
                elif not p_tags:
                    st.error("Select at least one interest tag.")
                else:
                    lat_val, lon_val = float(p_lat), float(p_lon)
                    if lat_val == 0.0 and lon_val == 0.0:
                        dname = st.session_state["cd_name"].strip()
                        located = False
                        if auto_geo_place:
                            try:
                                query = f"{pname}, {dname}" if dname else pname
                                g = geocode(query)
                                lat_val, lon_val = round(g["lat"], 5), round(g["lon"], 5)
                                located = True
                            except FetchError:
                                located = False
                        if not located:
                            c_la = float(st.session_state["cd_center_lat"])
                            c_lo = float(st.session_state["cd_center_lon"])
                            if c_la != 0.0 or c_lo != 0.0:
                                k = len(st.session_state["cd_draft_df"])
                                ang = math.radians(k * 72)
                                rad = 0.012 * (1 + k // 5)
                                lat_val = round(c_la + rad * math.sin(ang), 5)
                                lon_val = round(c_lo + rad * math.cos(ang), 5)
                            else:
                                st.error(
                                    "Enter coordinates or set the City center Lat/Lon (or click Locate city online) first."
                                )
                                lat_val = None
                    if lat_val is not None:
                        new_row = pd.DataFrame([{
                            "name": pname,
                            "tags": "|".join(p_tags),
                            "activity_type": (p_type or "sightseeing").strip(),
                            "entry_cost": float(p_cost),
                            "rating": float(p_rating),
                            "visit_hours": float(p_hours),
                            "lat": float(lat_val),
                            "lon": float(lon_val),
                        }])
                        st.session_state["cd_draft_df"] = pd.concat(
                            [st.session_state["cd_draft_df"], new_row], ignore_index=True
                        )
                        st.session_state["cd_feedback"] = (
                            "success",
                            f"Added '{pname}' ({lat_val:.4f}, {lon_val:.4f}) to draft.",
                        )
                        st.rerun()

    with right_b:
        with st.container(border=True):
            st.markdown(f"**3. Draft attractions ({len(st.session_state['cd_draft_df'])}) & preview map**")
            edited_draft = st.data_editor(
                st.session_state["cd_draft_df"],
                num_rows="dynamic",
                width="stretch",
                hide_index=True,
                key="cd_draft_editor",
                column_config={
                    "name": st.column_config.TextColumn("Place", required=True),
                    "tags": st.column_config.TextColumn("Tags (|)", required=True),
                    "activity_type": st.column_config.TextColumn("Type"),
                    "entry_cost": st.column_config.NumberColumn("Cost", min_value=0.0, format="Rs %.0f"),
                    "rating": st.column_config.NumberColumn("Rating", min_value=0.0, max_value=5.0, format="%.1f"),
                    "visit_hours": st.column_config.NumberColumn("Hours", min_value=0.5, max_value=24.0, format="%.1f"),
                    "lat": st.column_config.NumberColumn("Lat", min_value=-90.0, max_value=90.0, format="%.4f"),
                    "lon": st.column_config.NumberColumn("Lon", min_value=-180.0, max_value=180.0, format="%.4f"),
                },
                alt="Editable table of draft attractions for the new destination",
            )

            c_lat = float(st.session_state["cd_center_lat"])
            c_lon = float(st.session_state["cd_center_lon"])
            preview_deck = build_draft_preview_deck(
                edited_draft,
                center_lat=c_lat if (c_lat != 0.0 or c_lon != 0.0) else None,
                center_lon=c_lon if (c_lat != 0.0 or c_lon != 0.0) else None,
            )
            if preview_deck is not None:
                st.pydeck_chart(
                    preview_deck,
                    height=300,
                    alt="Preview map of draft attractions for the new destination",
                )
            else:
                st.caption("Set city center coordinates or add places to preview them on the map.")

            if st.button(
                "Save destination to database",
                type="primary",
                icon=":material/save:",
                width="stretch",
            ):
                d_name = " ".join(st.session_state["cd_name"].split())
                clean_draft = edited_draft.dropna(subset=["name", "lat", "lon"]).copy()
                if not d_name:
                    st.error("Destination name is required.")
                elif clean_draft.empty:
                    st.error("Add at least 1 valid place with coordinates before saving.")
                else:
                    try:
                        total_rows, warns = save_custom_destination(
                            d_name,
                            clean_draft,
                            multiplier=float(st.session_state["cd_mult"]),
                        )
                        st.session_state["cd_draft_df"] = clean_draft.reset_index(drop=True)
                        st.session_state["_pending_updates"]["trip_destination"] = d_name
                        st.session_state["distance_auto"] = True
                        warn_txt = (" Warnings: " + "; ".join(warns)) if warns else ""
                        st.session_state["cd_feedback"] = (
                            "success",
                            f"Saved '{d_name}' ({len(clean_draft)} places) to tripwise.db (total {total_rows} attractions).{warn_txt}",
                        )
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))

    with st.expander("Manage database destinations", icon=":material/database:"):
        dest_summary = (
            df.groupby("destination")
            .agg(places=("name", "count"), avg_lat=("lat", "mean"), avg_lon=("lon", "mean"))
            .reset_index()
            .sort_values("destination")
        )
        st.dataframe(
            dest_summary,
            hide_index=True,
            width="stretch",
            alt="Summary of all destinations stored in tripwise.db",
        )
        del_col1, del_col2 = st.columns([2, 1])
        with del_col1:
            del_target = st.selectbox("Select destination to delete", known_dests, key="cd_del_target")
        with del_col2:
            st.space("small")
            if st.button("Delete destination", icon=":material/delete:", type="secondary"):
                removed = delete_destination(del_target)
                if st.session_state.get("trip_destination") == del_target:
                    remaining = [x for x in known_dests if x != del_target]
                    st.session_state["_pending_updates"]["trip_destination"] = remaining[0] if remaining else ""
                st.toast(f"Deleted {removed} attraction(s) for '{del_target}'.")
                st.rerun()

# ---------------------------------------------------------------------------
# USER'S SAVED TRIPS
# ---------------------------------------------------------------------------
st.markdown("---")
with st.expander(f"📁 User's Saved Trips (@{current_user['username']})", expanded=True):
    filter_col1, filter_col2 = st.columns([2, 1])
    with filter_col1:
        st.caption("Trips stored in the database for your account:")
    with filter_col2:
        show_all = st.checkbox("Show trips from all users", value=False)

    target_user = None if show_all else current_user["username"]
    saved = list_trips(username=target_user)
    if len(saved):
        st.dataframe(saved, width="stretch", alt="User's saved trip plans from database")
    else:
        st.info(
            f"No saved trips yet for @{current_user['username']}. Click '💾 Save this plan to DB' above to save one!"
        )
