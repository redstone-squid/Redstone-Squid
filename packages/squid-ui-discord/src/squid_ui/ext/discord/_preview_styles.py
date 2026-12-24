"""Styles for the standalone and embedded Discord HTML previews."""

PREVIEW_CSS = """
.squid-view {
    display: grid;
    gap: 12px;
    box-sizing: border-box;
    max-width: 720px;
    padding: 16px;
    border-radius: 8px;
    background: #313338;
    color: #dbdee1;
    font: 14px/1.375 system-ui,sans-serif;
    overflow-wrap: anywhere;
}

.squid-view * {
    box-sizing: border-box;
}

.squid-panel {
    display: grid;
    gap: 12px;
    padding: 16px;
    border-left: 4px solid var(--squid-accent,#4e5058);
    border-radius: 4px;
    background: #2b2d31;
}

.squid-text {
    min-width: 0;
    white-space: pre-wrap;
}

.squid-text img {
    max-inline-size: 100%;
    block-size: auto;
}

.squid-text pre {
    overflow: auto;
}

.squid-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
}

.squid-button {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    margin: 0;
    min-width: 0;
    max-width: 100%;
    min-height: 32px;
    padding: 2px 16px;
    border: 0;
    border-radius: 3px;
    background: #4e5058;
    color: #fff;
    font: inherit;
    font-weight: 600;
    text-align: center;
}

.squid-button--primary {
    background: #5865f2;
}

.squid-button--success {
    background: #248046;
}

.squid-button--danger {
    background: #da373c;
}

.squid-button:disabled,.squid-button[aria-disabled=true] {
    opacity: .5;
}

.squid-link {
    text-decoration: none;
}

.squid-select {
    width: 100%;
    min-height: 40px;
    padding: 8px;
    border: 1px solid #1e1f22;
    border-radius: 3px;
    background: #1e1f22;
    color: #dbdee1;
}

.squid-section {
    display: grid;
    grid-template-columns: minmax(0,1fr) fit-content(45%);
    gap: 16px;
    align-items: center;
}

.squid-section>div {
    display: grid;
    gap: 8px;
}

.squid-text>:first-child {
    margin-top: 0;
}

.squid-text>:last-child {
    margin-bottom: 0;
}

.squid-thumbnail {
    max-width: 96px;
    max-height: 96px;
    border-radius: 4px;
}

.squid-thumbnail--medium {
    max-width: 64px;
    max-height: 64px;
}

.squid-thumbnail--small {
    max-width: 40px;
    max-height: 40px;
}

.squid-overflow>summary {
    list-style: none;
}

.squid-overflow__group {
    display: grid;
    gap: 4px;
    margin-top: 4px;
}

.squid-collapsible {
    display: grid;
    gap: 8px;
}

.squid-collapsible>details {
    padding: 8px 12px;
    border: 1px solid #3f4147;
    border-radius: 4px;
}

.squid-collapsible summary {
    font-weight: 600;
    cursor: pointer;
}

.squid-collapsible details>:not(summary) {
    margin-top: 8px;
}

.squid-gallery {
    display: grid;
    grid-template-columns: repeat(auto-fit,minmax(min(120px,100%),1fr));
    gap: 4px;
}

.squid-gallery:empty {
    display: none;
}

.squid-gallery img {
    width: 100%;
    border-radius: 4px;
}

.squid-separator {
    height: 1px;
    margin: 4px 0;
    border: 0;
    background: #3f4147;
}

.squid-separator[aria-hidden=true] {
    visibility: hidden;
}

.squid-separator--large {
    margin: 12px 0;
}

.squid-extension {
    padding: 8px;
    border: 1px dashed #6d6f78;
    border-radius: 3px;
}

.squid-subtext {
    font-size: 12px;
    color: #949ba4;
}

.squid-ansi-1 {
    font-weight: 700;
}

.squid-ansi-4 {
    text-decoration: underline;
}

.squid-ansi-40 {
    background: #002b36;
}

.squid-ansi-41 {
    background: #cb4b16;
}

.squid-ansi-42 {
    background: #586e75;
}

.squid-ansi-43 {
    background: #657b83;
}

.squid-ansi-44 {
    background: #839496;
}

.squid-ansi-45 {
    background: #6c71c4;
}

.squid-ansi-46 {
    background: #93a1a1;
}

.squid-ansi-47 {
    background: #fdf6e3;
}

.squid-ansi-30 {
    color: #4f545c;
}

.squid-ansi-31 {
    color: #dc322f;
}

.squid-ansi-32 {
    color: #859900;
}

.squid-ansi-33 {
    color: #b58900;
}

.squid-ansi-34 {
    color: #268bd2;
}

.squid-ansi-35 {
    color: #d33682;
}

.squid-ansi-36 {
    color: #2aa198;
}

.squid-ansi-37 {
    color: #ffffff;
}

.squid-text-spoiler {
    position: relative;
    border-radius: 3px;
    background: #1e1f22;
    cursor: pointer;
    box-decoration-break: clone;
    -webkit-box-decoration-break: clone;
}

.squid-text-spoiler>input {
    position: absolute;
    width: 1px;
    height: 1px;
    opacity: 0;
    margin: 0;
}

.squid-text-spoiler__content {
    visibility: hidden;
}

.squid-text-spoiler:has(>input:checked) {
    background: #ffffff1a;
}

.squid-text-spoiler>input:checked+.squid-text-spoiler__content {
    visibility: visible;
}

.squid-text-spoiler:has(>input:focus-visible) {
    outline: 2px solid #00a8fc;
    outline-offset: 2px;
}

.squid-spoiler {
    filter: blur(12px);
    transition: filter .15s;
}

.squid-spoiler:hover,.squid-spoiler:focus-within {
    filter: none;
}
""".strip()
