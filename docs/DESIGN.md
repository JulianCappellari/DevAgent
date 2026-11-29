# Workbench design

Experience mode is Product. The interface resembles an engineering workbench built around a stable commit. A persistent left rail locates the active repository, while the main view emphasizes the next action and the evidence produced.

Use slate-black surfaces and a warm lime accent for primary actions, current navigation and the active commit. The desktop sidebar aligns with the toolbar, uses a thin selection mark, and doubles as a Git index with real repository names and SHA references. On narrow screens it becomes an underlined navigation strip and the active commit appears in the toolbar. The introductory panel uses a branch graphic while the workspace is empty. Once a repository is available, the heading compresses and makes room for the indexed work and recent reviews.

Native dialogs, labels, buttons, inline status and a visible focus ring serve keyboard users. Navigation updates immediately and retains repository-row focus when rerendering. The two small sidebar controls use a 110 ms pointer-press transition with an ease-out curve. Keyboard, touch and reduced-motion users receive immediate feedback. The interface uses CSS shapes, text and inline line icons with zero external media requests.
