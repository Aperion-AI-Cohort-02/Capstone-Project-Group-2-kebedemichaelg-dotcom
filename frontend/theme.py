"""Static styling for the facilities workspace."""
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
/* Chat stays in the workspace; only message bubbles alternate sides. */
.st-key-chat_transcript { background:#fcfdfe; border-radius:1.05rem; }
.st-key-desk_panel { background:#fff; border-radius:1.05rem; box-shadow:0 6px 18px #173b6414; }
.st-key-desk_panel h3 { letter-spacing:-.025em; }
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
    height:100%; padding-top:3.75rem; padding-bottom:.5rem;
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
.st-key-desk_workspace [data-testid="stLayoutWrapper"]:has(> :is(.st-key-desk_columns,.st-key-chat_transcript,.st-key-desk_panel)),
.st-key-desk_columns,
.st-key-desk_columns [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-desk_panel),

.st-key-desk_columns [data-testid="stColumn"]:has(:is(.st-key-chat_transcript,.st-key-desk_panel)) > [data-testid="stVerticalBlock"] {
    flex:1 1 0; height:auto !important; min-height:0;
}
.st-key-desk_workspace,
.st-key-desk_columns [data-testid="stColumn"]:has(.st-key-chat_transcript) > [data-testid="stVerticalBlock"] {
    gap:.45rem;
}
.st-key-desk_columns [data-testid='stColumn']:has(:is(.st-key-chat_transcript,.st-key-desk_panel)) { min-height:0; }
/* Keep the row's Streamlit wrapper from collapsing when the preview opens. */
.st-key-desk_columns > [data-testid="stLayoutWrapper"]:has(> [data-testid="stHorizontalBlock"] .st-key-desk_panel) {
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
.st-key-desk_columns [data-testid="stColumn"]:has(:is(.st-key-chat_transcript,.st-key-desk_panel)) > [data-testid="stVerticalBlock"] {
    height:100% !important;
}
.st-key-desk_workspace :is(.st-key-chat_transcript,.st-key-desk_panel) {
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
    .st-key-desk_columns [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-desk_panel) {
        flex-direction:column; flex-wrap:nowrap; gap:.45rem;
    }
    .st-key-desk_columns [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-desk_panel) > [data-testid="stColumn"] {
        width:100% !important; flex:1 1 0;
    }
    .st-key-desk_columns [data-testid="stColumn"]:has(.st-key-desk_panel) {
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
</style>
""")
