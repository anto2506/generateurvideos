"""Choix proposés dans l'interface (voix, formats, fonds)."""

VOICES = [
    {"id": "fr-FR-DeniseNeural", "label": "Denise — France (femme)"},
    {"id": "fr-FR-HenriNeural", "label": "Henri — France (homme)"},
    {"id": "fr-FR-EloiseNeural", "label": "Éloïse — France (femme)"},
    {"id": "fr-FR-RemyMultilingualNeural", "label": "Rémy — France (homme)"},
    {"id": "fr-FR-VivienneMultilingualNeural", "label": "Vivienne — France (femme)"},
    {"id": "fr-CA-SylvieNeural", "label": "Sylvie — Canada (femme)"},
    {"id": "fr-CA-AntoineNeural", "label": "Antoine — Canada (homme)"},
    {"id": "fr-BE-CharlineNeural", "label": "Charline — Belgique (femme)"},
    {"id": "fr-CH-ArianeNeural", "label": "Ariane — Suisse (femme)"},
    {"id": "fr-FR-YvetteNeural", "label": "Yvette — France (femme)"},
    {"id": "fr-FR-YvesNeural", "label": "Yves — France (homme)"},
]

VOICE_IDS = {voice["id"] for voice in VOICES}

# Les réglages de sous-titres sont exprimés en pixels dans la résolution de sortie.
FORMATS = {
    "vertical": {
        "label": "Vertical 9:16",
        "hint": "Téléphone, réseaux sociaux",
        "width": 720,
        "height": 1280,
        "font_size": 44,
        "line_chars": 22,
        "margin_v": 150,
        "margin_lr": 36,
        "outline": 4,
        "shadow": 2,
    },
    "horizontal": {
        "label": "Horizontal 16:9",
        "hint": "YouTube, ordinateur",
        "width": 1280,
        "height": 720,
        "font_size": 40,
        "line_chars": 44,
        "margin_v": 56,
        "margin_lr": 56,
        "outline": 4,
        "shadow": 2,
    },
}

THEMES = {
    "aurore": {
        "label": "Aurore violette",
        "colors": ["0x0B1026", "0x4C1D95", "0xDB2777"],
    },
    "ocean": {
        "label": "Bleu océan",
        "colors": ["0x052E2B", "0x0E7490", "0x1D4ED8"],
    },
    "coucher": {
        "label": "Coucher de soleil",
        "colors": ["0x2A0B1E", "0xB45309", "0xF43F5E"],
    },
    "emeraude": {
        "label": "Vert émeraude",
        "colors": ["0x052E16", "0x0F766E", "0x65A30D"],
    },
}

THEME_IDS = set(THEMES)
