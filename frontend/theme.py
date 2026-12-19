"""Static styling and presentation-only summaries for the facilities desk."""
from html import escape

import streamlit as st


def apply_theme():
    st.html("""
<style>
:root { --workspace-muted:#4f657a; --workspace-line:#d9e5eb; }
[data-testid="stMainBlockContainer"] { max-width: 72rem; padding-top: 2.8rem; }
[data-testid="stMainBlockContainer"]:has(.st-key-portal_signin) {
    max-width:29rem; padding:clamp(3.65rem,10vh,6rem) 1.1rem 1rem;
}
.st-key-portal_signin { gap:.9rem; }
.st-key-portal_signin h1 { font-size:1.65rem; line-height:1.25; margin:0; padding:0; }
.st-key-portal_signin h3 { font-size:1.15rem; line-height:1.3; margin:0; padding:0; }
[data-testid="stSidebarContent"] { border-right:1px solid var(--workspace-line); }
[data-testid="stSidebar"] [role="radiogroup"] { gap:.35rem; }
[data-testid="stSidebar"] [role="radiogroup"] label { min-height:2.2rem; }
.st-key-app_hero { color:#f5fbff; background:linear-gradient(110deg,#122e48,#075e59);
                   padding:1.35rem 1.65rem 1.5rem; border-radius:1rem; margin-bottom:.85rem; }
.st-key-app_hero h1,.st-key-app_hero p { color:#f5fbff; }
.st-key-app_hero h1 { font-size:2rem; padding:.3rem 0; letter-spacing:-.03em; }
.st-key-app_hero p { margin:.22rem 0; }
.st-key-chat_context [data-testid="stCaptionContainer"] p { color:var(--workspace-muted); }
[data-testid="stChatMessage"] { border:1px solid var(--workspace-line); border-radius:.85rem;
                               background:#fff; padding:.8rem; }
[data-testid="stChatMessage"] pre,[data-testid="stText"] {
    white-space:pre-wrap; overflow-wrap:anywhere; font-family:inherit;
}
[data-testid="stChatMessage"] [data-testid="stCaptionContainer"] p { color:#234057; font-size:.84rem; font-weight:500; }
[data-testid="stMetric"] { min-height:5.2rem; background:#fff; padding:.8rem;
                          border-radius:.8rem; border:1px solid var(--workspace-line); }
[data-testid="stButton"] button { min-height:2.5rem; }
/* Sky-blue surfaces and brief interaction feedback. */
:root { --workspace-line:#cbdff2; --workspace-muted:#415c77; }
.st-key-app_hero { background:linear-gradient(115deg,#143653,#275a89);
                   border:1px solid #3b6d9a; box-shadow:0 10px 24px #173b641a; }
.st-key-chat_context { background:#ffffff; border-radius:1.05rem; }
.facilities-brand { display:flex; align-items:center; justify-content:space-between; gap:.5rem .9rem; flex-wrap:wrap; }
.facilities-brand-title { min-width:0; }
.facilities-brand-title h1 { margin:0; line-height:1.15; }
.facilities-brand-title p { margin:.28rem 0 0; font-size:.78rem; line-height:1.15; opacity:.92; }
.facilities-role { display:inline-block; color:#f5fbff; font-size:.85rem; font-weight:650;
                  padding:.26rem .62rem; border:1px solid #ffffff66; border-radius:999px; }
@media(max-height:560px) { .facilities-brand-title p { display:none; } }
/* Chat stays in the workspace; only message bubbles alternate sides. */
.st-key-chat_transcript { background:#fcfdfe; border-radius:1.05rem; }
[class*="st-key-desk_panel_"] { background:#fff; border-radius:1.05rem; box-shadow:0 6px 18px #173b6414; }
[class*="st-key-desk_panel_"] h3 { letter-spacing:-.025em; }
.st-key-chat_transcript [data-testid="stChatMessage"] {
    box-sizing:border-box; width:fit-content; max-width:min(82%,46rem); min-width:0;
    margin:.18rem auto .38rem 0; border:1px solid #e4e9ee; background:#f1f3f5;
    border-radius:1.2rem 1.2rem 1.2rem .35rem; padding:.72rem 1rem;
    color:#1c2732; box-shadow:none;
}
.st-key-chat_transcript [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
    margin-left:auto; margin-right:0; background:#c9ecfb; border-color:#baddec;
    border-radius:1.2rem 1.2rem .35rem 1.2rem; color:#102934;
}
.st-key-chat_transcript [data-testid="stChatMessage"] :is(
    [data-testid="stChatMessageAvatarUser"], [data-testid="stChatMessageAvatarAssistant"]) {
    display:none;
}
.st-key-chat_transcript [data-testid="stChatMessageContent"] { min-width:0; }
@media(max-width:600px) {
    .st-key-chat_transcript [data-testid="stChatMessage"] { max-width:94%; padding:.6rem .78rem; }
}
[data-testid="stChatInput"] { border-radius:1rem; }
/* Fill the visible chat page; size the Streamlit wrappers as well as their contents. */
[data-testid="stMain"]:has(.st-key-desk_workspace) { overflow-y:hidden; }
[data-testid="stMainBlockContainer"]:has(.st-key-desk_workspace) {
    height:100%; max-width:74rem; padding-top:3.45rem; padding-bottom:.5rem;
    padding-inline:clamp(.8rem,4.5vw,3.75rem);
}
[data-testid="stMainBlockContainer"]:has(.st-key-desk_workspace) > [data-testid="stVerticalBlock"] {
    height:100%; min-height:0; gap:.45rem;
}
[data-testid="stMainBlockContainer"]:has(.st-key-desk_workspace) .st-key-app_hero {
    padding:.55rem .9rem; margin-bottom:0; gap:.15rem;
}
[data-testid="stMainBlockContainer"]:has(.st-key-desk_workspace) .st-key-app_hero h1 {
    font-size:1.25rem; padding:0;
}
[data-testid="stMainBlockContainer"]:has(.st-key-desk_workspace) > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:has(h2) h2 {
    font-size:1.1rem; padding:.15rem 0;
}
[data-testid="stLayoutWrapper"]:has(> .st-key-desk_workspace),
.st-key-desk_workspace,
.st-key-desk_workspace [data-testid="stLayoutWrapper"]:has(> :is(.st-key-desk_columns,.st-key-chat_transcript,[class*="st-key-desk_panel_"])),
.st-key-desk_columns,
.st-key-desk_columns [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] [class*="st-key-desk_panel_"]),

.st-key-desk_columns [data-testid="stColumn"]:has(:is(.st-key-chat_transcript,[class*="st-key-desk_panel_"])) > [data-testid="stVerticalBlock"] {
    flex:1 1 0; height:auto !important; min-height:0;
}
.st-key-desk_workspace,
.st-key-desk_columns [data-testid="stColumn"]:has(.st-key-chat_transcript) > [data-testid="stVerticalBlock"] {
    gap:.45rem;
}
.st-key-desk_columns [data-testid='stColumn']:has(:is(.st-key-chat_transcript,[class*="st-key-desk_panel_"])) { min-height:0; }
/* Keep the row's Streamlit wrapper from collapsing when the preview opens. */
.st-key-desk_columns > [data-testid="stLayoutWrapper"]:has(> [data-testid="stHorizontalBlock"] [class*="st-key-desk_panel_"]) {
    flex:1 1 0; min-height:0; height:auto !important;
}
[data-testid="stMainBlockContainer"]:has(.st-key-desk_workspace) > [data-testid="stVerticalBlock"] > :not(:has(.st-key-desk_workspace)) {
    flex:none;
}
[data-testid="stMainBlockContainer"]:has(.st-key-desk_workspace) .st-key-app_hero {
    min-height:2.85rem; justify-content:center;
}
[data-testid="stMainBlockContainer"]:has(.st-key-desk_workspace) > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:has(h2) {
    min-height:1.9rem;
}
/* Columns are not flex parents for the inner vertical block. Fill their allocated height explicitly. */
.st-key-desk_columns [data-testid="stColumn"]:has(:is(.st-key-chat_transcript,[class*="st-key-desk_panel_"])) > [data-testid="stVerticalBlock"] {
    height:100% !important;
}
.st-key-desk_workspace :is(.st-key-chat_transcript,[class*="st-key-desk_panel_"]) {
    flex:1 1 0; height:100% !important; max-height:100% !important; min-height:0;
    overflow-y:auto !important; overscroll-behavior-y:contain; scrollbar-gutter:stable;
}
.st-key-desk_workspace [data-testid="stLayoutWrapper"]:has(> .st-key-desk_composer) { flex:none; }
.st-key-desk_workspace .st-key-desk_composer {
    z-index:4; background:#edf6ff; padding:.25rem 0 max(.25rem, env(safe-area-inset-bottom));
}
.st-key-desk_composer [data-testid="stHorizontalBlock"] { flex-wrap:nowrap !important; }
.st-key-desk_composer [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:first-child {
    flex:0 0 auto !important; width:auto !important; min-width:0 !important;
}
.st-key-desk_composer [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {
    flex:1 1 0 !important; width:auto !important; min-width:0 !important;
}
.st-key-ticket_description textarea {
    font: 1rem/1.6 system-ui, sans-serif !important; letter-spacing: normal;
    color:#172e46 !important; background:#fff !important;
    padding:.75rem .75rem 2.35rem !important; min-height:11.5rem; caret-color:#172e46;
}
.st-key-ticket_description textarea::placeholder { color:#52667c !important; opacity:1; }
[data-testid="stButton"] button,[data-testid="stFormSubmitButton"] button {
    transition:transform .15s ease, box-shadow .18s ease, background-color .18s ease;
}
[data-testid="stButton"] button:not(:disabled):hover,[data-testid="stFormSubmitButton"] button:not(:disabled):hover {
    transform:translateY(-2px); box-shadow:0 6px 14px #14365326;
}
[data-testid="stButton"] button:not(:disabled):active,[data-testid="stFormSubmitButton"] button:not(:disabled):active {
    transform:translateY(0) scale(.985);
}
:where(button,textarea,input):focus-visible { outline:2px solid #225b97; outline-offset:2px; }
.st-key-app_hero,.st-key-chat_context,.st-key-chat_transcript [data-testid="stChatMessage"]:last-child {
    animation:desk-in .24s ease-out both;
}
@keyframes desk-in { from { opacity:.55; transform:translateY(5px); } to { opacity:1; transform:translateY(0); } }
@media(prefers-reduced-motion:reduce) {
    .st-key-app_hero,.st-key-chat_context,.st-key-chat_transcript [data-testid="stChatMessage"],
    [data-testid="stButton"] button,[data-testid="stFormSubmitButton"] button {
        animation:none !important; transition:none !important; transform:none !important;
    }
}
@media(max-width:820px) {
    .st-key-desk_columns [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] [class*="st-key-desk_panel_"]) {
        flex-direction:column; flex-wrap:nowrap; gap:.45rem;
    }
    .st-key-desk_columns [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] [class*="st-key-desk_panel_"]) > [data-testid="stColumn"] {
        width:100% !important; flex:1 1 0;
    }
    .st-key-desk_columns [data-testid="stColumn"]:has([class*="st-key-desk_panel_"]) {
        order:-1; flex:0 0 min(26dvh,155px);
    }
}
@media(max-height:560px) {
    [data-testid="stMainBlockContainer"]:has(.st-key-desk_workspace) .st-key-app_hero > [data-testid="stElementContainer"]:not(:has(h1)) {
        display:none;
    }
}
@media(max-width:640px) {
    [data-testid="stMainBlockContainer"] { padding-left:.8rem; padding-right:.8rem; padding-top:2.5rem; }
    .st-key-app_hero { padding:1rem; }
    .st-key-app_hero h1 { font-size:1.5rem; }
    [data-testid="stHorizontalBlock"] { flex-wrap:wrap; gap:.5rem; }
    [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] { min-width:9rem; }
}
/* Chat and contextual results share one balanced, sky-blue desk. */
[data-testid="stAppViewContainer"]:has(.st-key-desk_workspace) {
    background:radial-gradient(ellipse at 83% 17%,#d1eaff,transparent 59%),#f2f8fd;
}
.st-key-desk_workspace [data-testid="stLayoutWrapper"]:has(> .st-key-desk_chat_shell),
.st-key-desk_columns [data-testid="stLayoutWrapper"]:has(> :is(.st-key-desk_chat_shell,.st-key-desk_stage)),
.st-key-desk_workspace :is(.st-key-desk_chat_shell,.st-key-desk_stage) {
    flex:1 1 0; min-height:0;
}
.st-key-desk_workspace .st-key-desk_chat_shell {
    gap:0; padding:0; border:1px solid #d4e4f0; border-radius:22px;
    overflow:hidden; background:#fff; box-shadow:0 10px 30px #1d497215;
}
.st-key-desk_workspace .st-key-chat_transcript {
    background:#fff; border-radius:0; padding:.48rem .75rem;
}
.st-key-desk_workspace .st-key-desk_composer {
    background:#fff; border-top:1px solid #d4e4f0;
    padding:.65rem .75rem max(.65rem,env(safe-area-inset-bottom));
}
.st-key-chat_transcript [data-testid="stChatMessage"] { background:#edf2f7; }
.st-key-chat_transcript [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
    background:#d5eaff; color:#143d71;
}
.st-key-desk_workspace .st-key-desk_stage {
    position:relative; isolation:isolate; perspective:900px; padding:14px;
    border:1px solid #c2dcef; border-radius:22px;
    background:radial-gradient(ellipse at 9% 49%,#b0d3f4,#dbedfb 41%,#e6f3fb 77%);
}
.st-key-desk_stage::before {
    content:""; position:absolute; left:8%; top:49%; width:24px; height:12px;
    background:#082343; border-radius:50%; pointer-events:none;
    box-shadow:inset 0 3px 5px #000,0 0 0 4px #a4cbed,0 0 26px 6px #75aee3;
    transform:translate(-50%,-50%) rotate(-12deg); opacity:.42;
}
.st-key-desk_stage [class*="st-key-desk_panel_"] {
    position:relative; border:1px solid #89b4df; border-radius:20px;
    background:linear-gradient(155deg,#fff 42%,#eaf6ff);
    box-shadow:0 23px 32px -13px #173c7070,0 9px 12px -6px #234c7580,0 4px 0 #91b3d5;
    transform-origin:0% 49%; animation:desk-emerge 1.4s ease-in-out both;
    transition:translate 200ms ease,box-shadow 200ms ease;
}
@keyframes desk-emerge {
    0% { opacity:.4; clip-path:circle(1% at 1% 49%);
         transform:translateX(15px) scale(.042) rotateY(-68deg) rotateZ(-12deg); }
    28% { opacity:.96; clip-path:circle(71% at 1% 49%);
          transform:translate(11px,-5px) scale(.57) rotateY(-36deg) rotateZ(-5deg); }
    65% { opacity:1; clip-path:circle(150% at 1% 49%);
          transform:translate(3px,-13px) scale(1.016) rotateY(6deg) rotateZ(.5deg); }
    92% { clip-path:circle(150% at 1% 49%); }
    100% { opacity:1; clip-path:none; transform:translateY(-4px) scale(1); }
}
.st-key-desk_stage [class*="st-key-desk_panel_even_"] { animation-name:desk-emerge-alternate; }
@keyframes desk-emerge-alternate {
    0% { opacity:.4; clip-path:circle(1% at 1% 49%);
         transform:translateX(15px) scale(.042) rotateY(-68deg) rotateZ(-12deg); }
    28% { opacity:.96; clip-path:circle(71% at 1% 49%);
          transform:translate(11px,-5px) scale(.57) rotateY(-36deg) rotateZ(-5deg); }
    65% { opacity:1; clip-path:circle(150% at 1% 49%);
          transform:translate(3px,-13px) scale(1.016) rotateY(6deg) rotateZ(.5deg); }
    92% { clip-path:circle(150% at 1% 49%); }
    100% { opacity:1; clip-path:none; transform:translateY(-4px) scale(1); }
}
@media(hover:hover) and (pointer:fine) {
    .st-key-desk_stage [class*="st-key-desk_panel_"]:hover {
        translate:0 -5px;
        box-shadow:0 32px 36px -13px #173c707d,0 12px 16px -6px #234c7580,0 4px 0 #91b3d5;
    }
}
.st-key-desk_close_results { align-self:flex-end; }
.desk-overview { margin:.1rem 0 .4rem; color:#142948; }
.desk-overview figcaption { color:#48627e; margin-bottom:.5rem; }
.desk-overview-row { display:grid; grid-template-columns:minmax(6rem,8rem) 1fr minmax(1.6rem,max-content);
                     gap:.55rem; align-items:center; margin:.35rem 0; font-size:.875rem; }
.desk-overview-track { height:10px; border-radius:8px; background:#dce9f5; }
.desk-overview-bar { display:block; height:100%; border-radius:8px; background:#3382d1; }
.desk-overview-row.urgent .desk-overview-bar { background:#bc542c; }
.desk-overview-row.closed .desk-overview-bar { background:#267c70; }
@media(max-width:820px) {
    .st-key-desk_columns [data-testid="stColumn"]:has([class*="st-key-desk_panel_"]) {
        flex:0 0 min(44dvh,285px); min-width:0; order:-1;
    }
    .st-key-desk_workspace .st-key-desk_stage { padding:9px; }
}
@media(prefers-reduced-motion:reduce) {
    .st-key-desk_stage::before,.st-key-desk_stage [class*="st-key-desk_panel_"] {
        animation:none !important; transition:none !important; translate:none !important;
    }
}

/* Manager dashboard. Encode shares and dollar comparisons differently. */
.dash-block,.dash-card { border:1px solid #c8daeb; border-radius:14px; padding:.8rem .9rem; color:#142948; }
.dash-block { background:#f6fbff; }
.dash-block h4 { margin:0 0 .25rem; padding:0; font-size:1rem; line-height:1.25; }
.dash-block h4 span { float:right; color:#315b83; font-size:.86rem; margin-left:.5rem; }
.dash-block p,.dash-card p { color:#425f7b; font-size:.82rem; line-height:1.36; margin:.3rem 0 0; }
.dash-stack { margin:.7rem 0 .5rem; display:flex; height:14px; border-radius:8px; overflow:hidden; }
.dash-stack span,.dash-money-track>span { display:block; height:100%; }
.dash-stack .amber,.dash-dot.amber { background:#ac5029; }
.dash-stack .blue,.dash-dot.blue,.dash-money-track .blue { background:#286fb2; }
.dash-key { display:grid; gap:.25rem; font-size:.84rem; }
.dash-key>div { display:grid; grid-template-columns:.62rem 1fr max-content; align-items:center; gap:.45rem; }
.dash-dot { width:.6rem; height:.6rem; border-radius:50%; }
.dash-key strong small { color:#496680; font-weight:500; }
.dash-ledger { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:.65rem; }
.dash-card.hold { background:#fff3e8; border-color:#efc7ab; }
.dash-card.paid { background:#e9f6f5; border-color:#b6d9d8; }
.dash-card.approved { background:#eaf1ff; border-color:#bed1ef; grid-column:1 / -1; }
.dash-card span { display:block; font-size:.83rem; font-weight:650; line-height:1.3; }
.dash-card strong { display:block; margin:.15rem 0; font-size:1.52rem; font-variant-numeric:tabular-nums; }
.dash-budget-row { margin-top:.45rem; }
.dash-budget-row>div:first-child { display:flex; justify-content:space-between; gap:.5rem; font-size:.84rem; }
.dash-budget-row small { display:block; color:#425f7b; font-size:.75rem; }
.dash-money-track { height:9px; margin-top:.25rem; background:linear-gradient(90deg,transparent calc(50% - .5px),#b9cde2 50%,transparent calc(50% + .5px));
                    border-inline:1px solid #b9cde2; }
.dash-money-track>span { border-radius:0 4px 4px 0; }
.dash-money-track .ink { background:#1c6870; }
.dash-money-track .purple { background:#65529c; }
.dash-axis { display:flex; justify-content:space-between; color:#425f7b; font-size:.75rem; margin-top:.2rem; }
.dash-budget .dash-budget-note { border-top:1px solid #d4e4f0; padding-top:.45rem; margin-top:.55rem; }
</style>
""")


def ticket_overview(tickets):
    """Render counts from the authorized list; each ticket counts exactly once."""
    closed = sum(row.get("status") in {"closed", "rejected"} for row in tickets)
    urgent = sum(row.get("urgency") == "urgent" and row.get("status") not in {"closed", "rejected"}
                 for row in tickets)
    rows = [("Urgent open", "urgent", urgent),
            ("Other open", "open", len(tickets) - urgent - closed),
            ("Closed / rejected", "closed", closed)]
    result_bars(f"{len(tickets)} tickets by status", rows)


def priority_overview(items):
    urgent = sum(row.get("urgency") == "urgent" for row in items)
    result_bars("Priority shortlist", [("Reported safety risk", "urgent", urgent),
                                        ("Other priorities", "open", len(items) - urgent)])


def result_bars(title, rows, *, format_value=str):
    """Compare like quantities. Omit missing/negative figures instead of making them zero."""
    rows = [(label, tone, value) for label, tone, value in rows if type(value) is int and value >= 0]
    if not rows:
        return
    largest = max(1, *(value for _, _, value in rows))
    bars = "".join(
        f'<div class="desk-overview-row {escape(tone, quote=True)}"><span>{escape(label)}</span>'
        f'<span class="desk-overview-track" aria-hidden="true"><span class="desk-overview-bar" '
        f'style="width:{value / largest:.2%}"></span></span>'
        f'<strong>{escape(format_value(value))}</strong></div>'
        for label, tone, value in rows
    )
    st.html(f'<figure class="desk-overview"><figcaption>{escape(title)}</figcaption>{bars}</figure>')
