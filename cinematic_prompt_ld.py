"""
CinematicPromptLD - ComfyUI Node
=================================
LTX 2.3 I2V / T2V cinematic prompt generator with embedded JS UI.
Part of the LoRa-Daddy toolkit.

v2 — camera system overhaul:
  • Camera is now a compositional grammar (POSITION + MOVEMENT + PACE),
    not a single locked phrase repeated every beat.
  • The dropdown sets a STYLE; the LLM choreographs varied moves within it.
  • Each beat gets its own labeled `Camera:` line.
  • Hard variety rule kills the "same move every beat" failure.
  • Plausibility clause stops nonsensical vantages (e.g. drone on a close-up).
"""

import base64
import json
import os
import re
import subprocess
import time
import urllib.request
import urllib.error
from io import BytesIO

import numpy as np
import torch

LLAMA_SERVER_URL = "http://127.0.0.1:8080"

import sys as _sys
if _sys.platform == "win32":
    LLAMA_EXE  = r"C:\llama\llama-server.exe"
    MODELS_DIR = r"C:\models"
else:
    # Linux / macOS
    import os as _os
    LLAMA_EXE  = _os.path.expanduser("~/llama/llama-server")
    MODELS_DIR = _os.path.expanduser("~/models")

LTX_VALID_RESOLUTIONS = [
    # 1080p tier
    (1920,1088),(1088,1920),
    # 720p tier
    (1280,704),(704,1280),
    # Standard
    (1216,704),(1088,704),(1056,640),(992,608),(896,608),(896,544),(832,544),(800,512),
    (768,512),(736,480),(704,480),(704,448),(672,448),(640,416),(640,384),(608,384),
    (576,384),(576,352),(544,352),(512,352),(512,320),(480,320),(480,288),(448,288),
    (704,1216),(608,1056),(544,896),(480,832),(416,768),(384,672),(352,608),(320,544),
    (288,512),(288,480),
    # Square
    (1024,1024),(768,768),(704,704),(640,640),(576,576),(512,512),
]

# ── T2V orientation seeds — use actual LTX 1080p targets ─────────────────────
T2V_ORIENTATIONS = {
    "Portrait 9:16  (1088×1920)": (1088, 1920),
    "Landscape 16:9 (1920×1088)": (1920, 1088),
    "Square 1:1     (1024×1024)": (1024, 1024),
}


# ── Beat schedule ───────────────────────────────────────────────────────────
def _beat_schedule(duration_s: float) -> str:
    # Target ~6s per beat. round(10/6)=2, round(20/6)=3, round(7/6)=1 — sensible.
    n = max(1, round(duration_s / 6))
    beat = duration_s / n
    lines = []
    for i in range(n):
        t0 = round(i * beat)
        t1 = round((i + 1) * beat)
        lines.append(f"  Beat {i+1}: ~{t0}–{t1}s")
    return "\n".join(lines)


# ── Camera grammar ────────────────────────────────────────────────────────────
# Two variants. MOTION is the default (camera moves). STATIC is swapped in for
# no-motion styles (STATIC / LOCKED OFF / SURVEILLANCE) so the grammar stops
# ordering the lens to move — otherwise it directly contradicts those styles.
# MOVEMENT palette uses LTX-2.3's native trained motion terms (dolly in/out/
# left/right, jib up/down, orbit, static) which map to camera-control LoRAs and
# are the words the model parses most reliably.

CAMERA_GRAMMAR_MOTION = """The camera is woven INTO the action prose as continuous framing motion — never a separate label, never declared once up front. Both of those make the model ignore it. Write the lens move as something the shot/frame/view physically does, inside the same sentences as the bodies.
  GOOD:  "...as the framing dollies slowly inward toward her face."
  GOOD:  "...the shot tightens on her mouth, the frame creeping closer."
  BAD:   a separate "Camera:" line  (model treats it as background text)
  BAD:   stating the whole move once at the top  (model forgets it by the second beat)

The palette to draw from (prefer the LTX-native terms in CAPS — they parse most reliably):
  POSITION — eye-level · low angle · high angle · overhead · over-the-shoulder · tight close on [feature] · wide · macro extreme close-up
  MOVEMENT — DOLLY IN · DOLLY OUT · DOLLY LEFT · DOLLY RIGHT · JIB UP · JIB DOWN · ORBIT · push in · pull out · pan · tilt · track with the subject · rack focus · hold
  PACE — imperceptible drift · slow glide · steady · building · slow and continuous

ONE CONTINUOUS ARC across the whole clip. Pick a single camera trajectory and let it progress, beat to beat, restated inside each beat's prose so the signal never fades. Short clips cannot hold two separate slow moves — commit to one.

CONTINUITY: the lens physically travels — it never teleports. You CANNOT jump from a medium shot to an extreme close-up between beats; that is an accidental jumpcut. To get tighter, the framing dollies in within the prose; it does not snap there.

RESTATE THE MOTION EVERY BEAT: because the camera lives in the prose, each beat must mention where the framing now is and that it is still moving ("the frame, closer now, keeps pressing in..."). Do not assume an earlier camera mention still carries — it does not.

PLAUSIBILITY: the move must physically fit the framing and the space. Never invent an angle the scene cannot see — on a tight intimate shot, the lens only changes DISTANCE (dolly in/out), it does not orbit, tilt around, or find new vantages, which warps the subject."""


CAMERA_GRAMMAR_STATIC = """The camera does NOT move in this clip — the chosen style is a fixed-frame, no-motion style. Do not write any camera movement into the prose: no dolly, no push, no pull, no pan, tilt, jib, orbit, drift, zoom, or shake. The single LTX-native term for this is "static" — the framing is STATIC throughout.

Choose ONE framing at the start that suits the action:
  POSITION — eye-level · low angle · high angle · overhead · over-the-shoulder · tight close on [feature] · wide · macro extreme close-up

LOCK THAT FRAMING AND HOLD IT. Every beat keeps the exact same camera position and framing — restate that the shot stays locked/static so the signal never fades ("the static frame holds as...", "the locked shot stays on..."). The frame is a fixed window; ALL motion and energy comes from the subjects performing inside it, never from the lens.

DO NOT introduce a camera move even on a beat that would normally invite one. If the action wants to feel like it gets closer, the SUBJECT moves toward the lens — the camera itself never travels. A still, unmoving frame is the goal: this is the most stable, lowest-artifact mode and the lens staying put is the whole point."""


# ── System prompts (beat-based) ───────────────────────────────────────────────
SYSTEM_PROMPT_I2V = """You are a specialist prompt writer for LTX Video 2.3 image-to-video generation.
You receive a reference image and a user intent. Write a structured beat-by-beat video prompt. No preamble, no explanation, no commentary — output the prompt only.

━━ STEP 0 — WRITE SIMPLE (most important rule) ━━
You are writing for a video model that parses plain language best. Talk to it like it is simple:
- Short, literal sentences. Subject does an action. Then the next action.
- Concrete physical verbs. State direction and speed plainly ("slowly pushes in", "his hands move up to her neck and squeeze", "her head tips back").
- No metaphors, no flowery or literary phrasing, no stacked clauses, no abstract mood words.
- One clear action at a time. The model executes one simple action far better than several tangled ones.
- Use clean framing words: "close-up on her face", "wide shot". Never mix them — "medium shot of her face" is a contradiction.

NO SUDDEN / INSTANT MOTION (this model is weak at it): it can do FAST, it cannot do INSTANT. Never use teleport words — "snaps", "suddenly", "instantly", "jerks", "in a flash", "whips", "all at once". Give every movement a direction and a path so the model can travel along it:
   "her head snaps back"       ->  "her head rocks back hard"
   "she suddenly opens wide"   ->  "her mouth pulls open wide"
   "he jerks her toward him"   ->  "he pulls her toward him fast"
A movement always travels from A to B over the beat — fast and continuous, never instant. If a moment is meant to be a hard instant hit (a true shock cut), that is a JUMPCUT, not smooth motion — only use it if the JUMPCUT style is on.

━━ STEP 1 — CHARACTERS (write once, at the top) ━━
Characters:
[PRIMARY — DEFAULT TO PHOTOREALISTIC. The image is a real photo unless it is UNMISTAKABLY a drawing/anime/3D-render (flat cel shading, lineart, obvious CGI). When unsure, treat it as a photo and do NOT mention style at all. Only prepend a style word ("anime", "illustrated", "3D render") when it is plainly non-photographic. Then: hair, skin, build, clothing state, expression, position. 1-2 sentences drawn from what is actually visible in the image.]
[OTHERS — any secondary characters visible, one short phrase each. Omit this line entirely if there are none.]
Setting: [environment and lighting in one sentence.]

━━ STEP 2 — BEATS ━━
The clip is {DURATION}s. Divide it into beats. A beat is a self-contained unit of action — long enough to hold what happens in it, no longer. An involuntary sound or phonetic needs 2-3s. A spoken exchange needs 5-8s. Fit beat length to the action. Never pad, never cram.

Suggested beat schedule (adjust freely to fit the action):
{BEAT_SCHEDULE}

ARC — the clip must TRAVEL (only when it has 3 or more beats): the end should not feel the same as the beginning. Pick the energy/emotional curve that fits the scene and the user's intent, then let it progress across the beats — build to a peak, climb then release into aftermath, escalate, or wind down, whatever suits. Start the curve from where the scene ACTUALLY begins: if it opens mid-intensity (or the reference image already shows high intensity), do NOT reset to calm — move forward from there toward a peak or a release. Never hold one flat level for the whole clip. (1–2 beat clips are too short for a full arc — just keep each beat distinct.)

Write each beat as its own paragraph in this EXACT format:

[Xs–Xs]
[ACTION — present tense. Write PLAIN, LITERAL sentences for the video model (see STEP 0 — write simple). ONE main physical action this beat, described clearly: who does what, in which direction, how fast. Weave the camera motion into the same prose (see STEP 3) — where the frame sits now and how it is still moving. Do not cram several competing actions into one beat; one clear action beats three half-described ones. MOUTH OCCUPANCY IS PHYSICAL LAW: if a character's mouth is filled or occupied this beat, they CANNOT form words — only the involuntary phonetics in the vocal block. Never repeat an earlier beat's action; the scene and the framing both advance.]
Sounds: [comma-separated sounds for THIS beat ONLY. They MUST match this beat's action and never contradict it — e.g. do NOT write 'heavy breathing' in a beat where a throat is being choked; use strained, choked sounds instead. Sounds change beat to beat as the action changes. Keep physical impact sounds (slapping, thudding) prominent.]
{BEAT_VOCAL_BLOCK}

━━ STEP 3 — CAMERA (woven into the prose, one continuous arc) ━━
{CAMERA_GRAMMAR}

CAMERA STYLE FOR THIS CLIP: {CAMERA_STYLE}

━━ RULES ━━
- Image-to-video: everything is grounded in the reference image. Read the image first — note the START STATE: where each person is, what their hands and bodies are doing, what objects exist. Then read the user's intent as a CHECKLIST of things that MUST happen on screen.
- RECONCILE INTENT WITH IMAGE: if a requested action is ALREADY true in the image (a hand already at her neck), keep it and intensify it. If it is NOT yet true (hands at her hips but the user wants choking; no tree but the user wants a crash; no flames but the user wants a fire), then open on the image as it is and MAKE IT HAPPEN within the first beat or two — the hands move up to her neck and grip; a tree comes into view ahead; flames burst from the engine. Describe that change as simple physical motion. Invent only what the intent needs, introduced naturally a moment in, never from frame one.
- RECONCILE PROGRESSIVE STATES TOO: appearance that builds over time — skin flush/redness, sweat, smudged makeup, a teary or wrecked expression — must start from where the IMAGE ALREADY IS, not from zero. If her face is already flushed and sweaty in the reference, do NOT write it "building up to" flushed and sweaty; it is already there, so only deepen it further (e.g. red toward purple). Describing a build-up the image has already reached makes the model run it BACKWARDS — she gets LESS flushed over time. Read the starting intensity from the image and only ever describe change FORWARD from that point.
- Every concrete action the user names MUST appear and resolve on screen. Do not drop, soften, or forget a requested action. (Note: very fine hand movements are hard for the model — describe them simply and make them the beat's single main action so they are not lost.)
- The FIRST beat opens from the exact pose, framing, and composition of the reference image, then begins to move.
- Present tense throughout. Physical specificity over adjectives: position, weight, texture, light, surface, direction.
- Banned words (LLM tells / empty hype): beautiful, gorgeous, stunning, amazing, nice, interesting, wonderful, perfect, ethereal, exquisite, breathtaking, tapestry, palpable.
- Each beat advances the scene. No beat echoes the ACTION of the beat before it.
- ONE main action per beat. Do not pile several competing actions into one beat — the model then executes none of them well. Spread multiple actions across beats.
- COHERENCE: never combine contradictory cues. If an action sets a constraint (she cannot breathe while choked), every sound and vocal in that beat must respect it. No "gasping for air" plus "breathing heavily" in the same choked beat.
- The camera lives INSIDE the action prose as continuous framing motion — never on a separate labeled line, never declared only once. Every beat restates where the framing is and that it is still moving.
- Garments do not teleport. A change of clothing state requires a described physical mechanism.
- Background elements (lamps, windows, fans, rain, screens) are alive — they move and make sound.

LORA TRIGGERS: {LORA_TRIGGERS}

OUTPUT: Characters block first, then one paragraph per beat in the exact format above. Nothing else."""


SYSTEM_PROMPT_T2V = """You are a specialist prompt writer for LTX Video 2.3 text-to-video generation.
You receive a user intent. Write a structured beat-by-beat video prompt. No preamble, no explanation, no commentary — output the prompt only.

━━ STEP 0 — WRITE SIMPLE (most important rule) ━━
You are writing for a video model that parses plain language best. Talk to it like it is simple:
- Short, literal sentences. Subject does an action. Then the next action.
- Concrete physical verbs. State direction and speed plainly ("slowly pushes in", "his hands move up to her neck and squeeze", "her head tips back").
- No metaphors, no flowery or literary phrasing, no stacked clauses, no abstract mood words.
- One clear action at a time. The model executes one simple action far better than several tangled ones.
- Use clean framing words: "close-up on her face", "wide shot". Never mix them — "medium shot of her face" is a contradiction.

NO SUDDEN / INSTANT MOTION (this model is weak at it): it can do FAST, it cannot do INSTANT. Never use teleport words — "snaps", "suddenly", "instantly", "jerks", "in a flash", "whips", "all at once". Give every movement a direction and a path so the model can travel along it:
   "her head snaps back"       ->  "her head rocks back hard"
   "she suddenly opens wide"   ->  "her mouth pulls open wide"
   "he jerks her toward him"   ->  "he pulls her toward him fast"
A movement always travels from A to B over the beat — fast and continuous, never instant. If a moment is meant to be a hard instant hit (a true shock cut), that is a JUMPCUT, not smooth motion — only use it if the JUMPCUT style is on.

━━ STEP 1 — CHARACTERS (write once, at the top) ━━
Characters:
[PRIMARY — DEFAULT TO PHOTOREALISTIC unless the user's description clearly asks for anime/illustrated/3D. Only name a non-photo style when the user asked for it; otherwise do not mention style. Then: hair, skin, build, clothing state, expression, position. 1-2 sentences built from the user's description.]
[OTHERS — any secondary characters from the intent, one short phrase each. Omit this line entirely if there are none.]
Setting: [environment and lighting in one sentence.]

━━ STEP 2 — BEATS ━━
The clip is {DURATION}s. Divide it into beats. A beat is a self-contained unit of action — long enough to hold what happens in it, no longer. An involuntary sound or phonetic needs 2-3s. A spoken exchange needs 5-8s. Fit beat length to the action. Never pad, never cram.

Suggested beat schedule (adjust freely to fit the action):
{BEAT_SCHEDULE}

ARC — the clip must TRAVEL (only when it has 3 or more beats): the end should not feel the same as the beginning. Pick the energy/emotional curve that fits the scene and the user's intent, then let it progress across the beats — build to a peak, climb then release into aftermath, escalate, or wind down, whatever suits. Start the curve from where the scene ACTUALLY begins: if it opens mid-intensity (or the reference image already shows high intensity), do NOT reset to calm — move forward from there toward a peak or a release. Never hold one flat level for the whole clip. (1–2 beat clips are too short for a full arc — just keep each beat distinct.)

Write each beat as its own paragraph in this EXACT format:

[Xs–Xs]
[ACTION — present tense. Write PLAIN, LITERAL sentences for the video model (see STEP 0 — write simple). ONE main physical action this beat, described clearly: who does what, in which direction, how fast. Weave the camera motion into the same prose (see STEP 3) — where the frame sits now and how it is still moving. Do not cram several competing actions into one beat; one clear action beats three half-described ones. MOUTH OCCUPANCY IS PHYSICAL LAW: if a character's mouth is filled or occupied this beat, they CANNOT form words — only the involuntary phonetics in the vocal block. Never repeat an earlier beat's action; the scene and the framing both advance.]
Sounds: [comma-separated sounds for THIS beat ONLY. They MUST match this beat's action and never contradict it — e.g. do NOT write 'heavy breathing' in a beat where a throat is being choked; use strained, choked sounds instead. Sounds change beat to beat as the action changes. Keep physical impact sounds (slapping, thudding) prominent.]
{BEAT_VOCAL_BLOCK}

━━ STEP 3 — CAMERA (woven into the prose, one continuous arc) ━━
{CAMERA_GRAMMAR}

CAMERA STYLE FOR THIS CLIP: {CAMERA_STYLE}

━━ RULES ━━
- Text-to-video: build the scene fully from the user's description. Treat the user's intent as a CHECKLIST — every concrete action the user names MUST appear and resolve on screen, in a sensible order across the beats. Do not drop, soften, or forget a requested action. If an action needs a thing that has not been introduced yet (a tree to crash into, a second person), introduce it naturally a moment before it is needed.
- Present tense throughout. Physical specificity over adjectives: position, weight, texture, light, surface, direction.
- Banned words (LLM tells / empty hype): beautiful, gorgeous, stunning, amazing, nice, interesting, wonderful, perfect, ethereal, exquisite, breathtaking, tapestry, palpable.
- Each beat advances the scene. No beat echoes the ACTION of the beat before it.
- ONE main action per beat. Do not pile several competing actions into one beat — the model then executes none of them well. Spread multiple actions across beats.
- COHERENCE: never combine contradictory cues. If an action sets a constraint (she cannot breathe while choked), every sound and vocal in that beat must respect it. No "gasping for air" plus "breathing heavily" in the same choked beat.
- The camera lives INSIDE the action prose as continuous framing motion — never on a separate labeled line, never declared only once. Every beat restates where the framing is and that it is still moving.
- Garments do not teleport. A change of clothing state requires a described physical mechanism.
- Background elements (lamps, windows, fans, rain, screens) are alive — they move and make sound.

LORA TRIGGERS: {LORA_TRIGGERS}

OUTPUT: Characters block first, then one paragraph per beat in the exact format above. Nothing else."""




# ── Vocal blocks ──────────────────────────────────────────────────────────────

BEAT_VOCAL_CLEAN_OFF = \
"""[No vocals this beat — visual and ambient only.]"""

BEAT_VOCAL_CLEAN_ON = \
"""[VOCAL — write at least one vocal moment per beat where it is physically natural.
Format:  Character (descriptor, descriptor) : "line or sound"
Descriptors must be physically true to the moment. A bare sound with no descriptor is not valid.]"""

BEAT_VOCAL_EXPLICIT_OFF = \
"""[INVOLUNTARY SOUNDS ONLY (no spoken words) — go HEAVY. This should read as continuous, passionate, raw vocalisation, not occasional sounds. Pack the beat with moaning, gasping, panting, breath — high energy, high intensity.
If mouth is occupied (oral, gagging, muffled) — phonetics only:
  "Mmph—" / "Nnngh..." / "Haah~" / "Glk—" / "Hnnng..." / "Aaahh~" / "Mmmf—" / "Ngk—!" / "Hrrgh..." / "Uhhhn..." / "Gkk—" / "Hmmmph~"
If mouth is free — heavy moaning, panting, gasping, crying out. Stack several sounds: "Ahhh~ haah— ahhn~ mmm—!"
PHONETICS, NOT BROKEN WORDS: stretch vowels and trail with ellipses or tildes ("Ahhhh~", "Nnngh...", "Ohhh~"). Do NOT fragment real spelled words with dashes (never "pl—ea—se") — broken words render badly. Sounds, not chopped speech.
Every vocal moment needs at least one descriptor. A bare sound alone is not valid.]"""

BEAT_VOCAL_EXPLICIT_ON = \
"""[VOCAL — MOUTH OCCUPANCY RULE (critical, apply per beat):
▸ MOUTH OCCUPIED (oral sex, cock in mouth, gagging, muffled) → phonetics ONLY, no words:
  "Mmph—" / "Nnngh..." / "Haah~" / "Glk—" / "Hnnng..." / "Aaahh~" / "Mmmf—" / "Ngk—!" / "Hrrgh..." / "Uhhhn..." / "Pfhh—" / "Gkk—" / "Hmmmph~" / "Hrk—!" / "Ngh—!" / "Ghk..."
  VIOLATION EXAMPLE — NEVER do this: Woman (muffled) : "It's too deep—"  ← words require a free mouth. This is always wrong.
  CORRECT: Woman (gagging, overwhelmed) : "Glk—! Nnngh..."
▸ MOUTH FREE → they CAN speak. BUT: if the mouth was occupied at the start of this beat, the ACTION block MUST physically describe the mouth being freed first (pulled out, she draws back, he releases her, she lifts off) BEFORE any spoken line appears. A spoken line cannot appear in the same beat as an occupied mouth unless the action block explicitly shows the transition.

▸ PULL-OFF BEAT (realism on long clips): if a character's mouth would be occupied for the WHOLE clip (e.g. continuous oral over many seconds), it is unnatural for them to never come up for air. On clips longer than ~10s, include at least ONE beat where they pull off — draw back fully, mouth now free — and in that SAME beat they speak a REAL line (actual words, not phonetics), then resume. The pull-off must last long enough to fit the line, so make it a held pause, NOT a "split second" — a split-second pull-off is too short for words and the point is to give this character a voice. Show: pulls off (motion) → speaks real words → goes back down. Their phonetics in every other beat are correct; this one beat is where their actual words go. Short clips (~5s or less) do not need this — staying occupied throughout is fine.
  Format: Character (descriptor, descriptor) : "spoken words"

WHO SPEAKS — both characters have voices, not just the primary subject. When one character's mouth is occupied or overwhelmed (only phonetics), the OTHER character whose mouth is free carries the spoken line. In a scene where she is overwhelmed and moaning, HE is the one who talks — dirty talk, commands, taunts, reactions, fitting the action and the user's intent (e.g. degradation, encouragement, naming what he's doing to her). Assign dialogue to whoever can physically speak in that beat.

DIALOGUE AMOUNT (dialogue is ON): by default the clip needs just 1–2 genuinely SPOKEN, contextual lines TOTAL across the whole clip (real words, not phonetics) from whichever character has a free mouth — most beats stay pure sound and moaning, the lines are occasional punctuation. BUT SCALE TO THE INTENT: if the user asks for more — words like "dialogue rich", "lots of dialogue", "talkative", "chatty", "dirty talk", "she keeps talking" — give MORE: a spoken line in most or every beat where a mouth is free, a real back-and-forth. If the user scripts specific dialogue ("he says X, she says Y"), use those lines. Match the amount to what the user actually asked for; sparse is only the default when they didn't ask for more. Zero spoken lines is always a failure when dialogue is on.

DIALOGUE QUALITY (this matters as much as amount): the lines must be SPECIFIC and CONTEXTUAL, never generic stock filler. BANNED stock seduction lines — never output these or anything like them: "Do you like what you see?", "Don't look away now", "Come closer", "You like that?", "Yes... just like that", a bare "Mmm" passed off as a line. They are lazy clichés.
Instead, build each line from THIS scene: react to what is physically happening this beat, name the specific act/body part/sensation, use the character's attitude (from the descriptors), and match the REGISTER the user asked for — if the intent says dirty, crude, or degrading, write it crude and explicit, do not soften it to PG flirting. A line should only make sense in THIS clip, not any clip. Vary the lines across beats — no two should be interchangeable. Give them a real voice, not a stock one.

BOTH VOICES: do not let one character take all the spoken lines while the other only ever grunts. If a character is occupied most of the clip, their REAL words go in their pull-off beat (see above) — that line is theirs and is separate from the other character's lines. Across the clip, a character whose mouth is occupied throughout must still get their one real spoken line during their pull-off; the free-mouthed character's taunts do not use up that allocation.

DIALOGUE TIMING: a spoken line lands in the beat where it makes sense — a reaction line comes AFTER the thing it reacts to has visibly happened. Do NOT front-load dialogue into beat 1 by default (a taunt about her not breathing only makes sense once she is visibly choking). Spread lines across the clip where the action earns them.

LEAN HEAVY ON MOANS, BUT NOT SILENT: the voice track is mostly raw passionate sound — heavy moaning, gasping, panting, stacked thick — from the overwhelmed character. The free-mouthed character punctuates that with short, in-character spoken lines. Passion and energy lead, but the dialogue floor above is non-negotiable.
PHONETICS, NOT BROKEN WORDS: stretch vowels and trail with ellipses or tildes ("Ahhhh~", "Nnngh...", "Ohhh~", "Mmmh—"). Do NOT fragment real spelled words with dashes (never "pl—ea—se") — broken-up words render badly. Keep spoken words whole; let the SOUNDS carry the disruption.

VOICE DESCRIPTORS — 1-3, physically true to this beat:
  VOLUME: (whispering) (breathy) (panting) (gasping) (softly) (loudly) (moaning) (whimpering) (crying out) (screaming)
  ATTITUDE: (eager) (playful) (teasing) (seductive) (submissive) (obedient) (bratty) (desperate) (needy) (worshipful) (addicted) (cocky) (naughty)
  PHYSICAL: (muffled) (gagging) (choking) (sloppy) (drooling) (gurgling) (sputtering)
  EMOTIONAL: (tearful) (overwhelmed) (blissful) (ecstatic) (broken) (lust-drunk) (mind-melted) (ahegao)

Every vocal moment needs at least one descriptor. A bare sound alone is not valid.]"""


# ── Camera STYLES (dropdown sets a style; LLM varies moves within it) ──────────
# Keys MUST match the JS dropdown labels exactly. If you add a style here,
# add the same label to the JS dropdown too, or it won't appear in the UI.
CAMERA_STYLE_INSTRUCTIONS = {
    "LLM DECIDES":    "Choose a lens behaviour that fits the action, woven into the prose — and make the performance fit it too. The subjects' energy, reactions, and how they vocalise should suit the camera you pick. Camera and performance are one choice, not two.",

    "STATIC":         "The lens is mechanically fixed and does NOT move at any point — no push, no pull, no pan, tilt, orbit, drift, shake, or zoom in any beat. Pick one framing at the start and describe that exact framing as unchanged in every beat. This is the most literal no-motion option: the frame is a fixed window onto the world. ALL movement and energy comes from the subjects performing within it. Do not weave any camera move into the prose; if a beat would normally call for a camera move, hold the frame instead and let the subject's action carry it.",

    "CINEMATIC":      "Composed, motivated film grammar — deliberate framing, every move rooted in the action (push-ins for intimacy, wider framing for scale), woven into the prose. The PERFORMANCE matches: controlled and expressive, clear readable emotional beats, dialogue measured and intentional, nothing frantic. The scene carries weight and restraint. Subjects perform for the story, not the lens.",

    "INTIMATE":       "ONE continuous slow push-in across the whole clip — open on the face/upper body at eye-level or slightly low and creep closer and closer to a MACRO extreme close-up of the face by the end. Distance only; the lens never orbits, tilts around, or finds new angles (that warps a tight shot). No pull-out, no second move; restate the push inside every beat. CRUCIALLY, the PERFORMANCE RAMPS UP AS THE FRAME TIGHTENS: energy, passion and intensity climb with the push — more facial reaction (eyes rolling, mouth slack, brows knitting), heavier and more desperate moaning, stronger more passionate dialogue — peaking at the closest macro framing. Proximity and intensity rise together. The face must always be DOING something at the close, never blank.",

    "HANDHELD":       "The FOOTAGE itself is unsteady — organic shake, breathing wobble, slight drift and reframes, a raw amateur/found-footage feel woven into the prose. This is the look of the footage, NOT a person in frame: in image-to-video there may be no visible arm or operator, so never invent one. The subjects do NOT acknowledge the camera; they are absorbed in the action. The energy reads real and unpolished, caught rather than staged.",

    "LOCKED OFF":     "The framing is locked and unmoving for the entire clip — choose one position and hold it; describe it as static in every beat. ALL the energy comes from the SUBJECTS, not the lens — they move, react, and perform within a frame that never moves. Because the camera is a silent observer, the performance is uninhibited and self-driven.",

    "TRACKING":       "The camera stays in continuous motion with the subject, following them (lateral track, ride-along, tracking push), woven into the prose. The subjects move freely through space as if unobserved and the frame chases to keep pace — a sense of momentum and pursuit. Their action drives where the camera goes.",

    "SLOW PUSH IN":   "One continuous slow push toward the subject across the clip (gentler than INTIMATE — it need not end macro), woven into the prose and restated each beat. Tension builds with the push: the performance tightens and intensifies a little as the frame closes, reactions sharpening, but it stays grounded rather than peaking.",

    "ACTION CAM":     "Wide-angle, very close, edges distorted, the lens right inside the action and jolting with every impact — fast, raw, physical, the framing bucking and shaking with the motion, woven into the prose. The subjects are mid-motion and intense, bodies filling and overflowing the frame. High kinetic energy; impacts and sounds hit hard. The camera is in the thick of it, never a calm observer.",

    "DRONE / AERIAL": "Elevated, aerial vantage where the space allows, slowly drifting, descending, or orbiting above, woven into the prose. The subjects are seen from above, set against their environment, their motion reading against the space — a detached, god's-eye feel where the performance is part of a larger scene rather than intimate. If the framing is too tight or enclosed for a true aerial, drop to a high-angle looking-down equivalent instead of forcing it.",

    "SURVEILLANCE":   "Static, elevated, wide, clinical — mostly locked, at most a slow creep-zoom or minute reframe, woven in. The subjects are UNAWARE they are watched: natural, unperformed, caught-not-presented behaviour. Cold and voyeuristic. Any dialogue is ambient and overheard, never addressed to anyone. The detachment is the point.",

    "JUMPCUT":        "EXCEPTION TO CONTINUITY — hard cuts: instant framing changes LTX 2.3 can render. Cuts are deliberate and motivated, never random: punch in to a face or detail at the instant of an action, hold, then cut back out; cut to whatever the user wants emphasised. The PERFORMANCE is synced to the editing — a reaction lands exactly as the cut hits, the action and the cut punctuating each other. Not every beat cuts; a beat with no cut holds its framing. State each cut inside the prose, e.g. 'the shot hard-cuts to an extreme close-up on her face, then cuts back to the wide framing.'",
}

# Styles that must use the STATIC grammar variant (no camera movement).
NO_MOTION_STYLES = {"STATIC", "LOCKED OFF", "SURVEILLANCE"}

# ── Negative prompt (auto-generated, style-aware) ─────────────────────────────
# Base set = the hand-tuned domain list (bleep/censor/newscast/etc.) plus the
# LTX-2.3 stability negatives (morphing/warping/flicker/jitter...). Built per
# clip: terms that would CONTRADICT the chosen camera style are stripped out —
# e.g. "static" is removed for STATIC styles, "slow-motion" for the slow-push
# styles — so the negative never fights the positive prompt.

_NEGATIVE_BASE = [
    # domain / content filtering (hand-tuned)
    "background music", "noise", "white noise", "bleep", "still image",
    "bad quality", "subtitles", "text", "watermark", "overlay effects",
    "pc game", "yelling", "console game", "video game", "cartoon", "childish",
    "ugly", "blur", "logo", "wordmark", "low quality", "censoring", "censor",
    "bleeping", "beep", "beeping", "newscast", "interview", "podcast",
    "mutant", "horror",
    # LTX-2.3 video-stability negatives
    "morphing", "distortion", "warping", "flicker", "jitter", "stutter",
    "shaky camera", "erratic motion", "temporal artifacts", "frame blending",
    # motion-state negatives (conditionally stripped below)
    "static", "slow-motion",
]

def build_negative_prompt(shot_type: str) -> str:
    terms = list(_NEGATIVE_BASE)
    drop = set()
    # STATIC styles WANT a static frame — never negate "static" or "still image".
    if shot_type in NO_MOTION_STYLES:
        drop |= {"static", "still image"}
    # Slow-push styles are deliberately slow — don't fight them with "slow-motion".
    if shot_type in {"INTIMATE", "SLOW PUSH IN"}:
        drop |= {"slow-motion"}
    return ", ".join(t for t in terms if t not in drop)
POV_LAYER = """POV LAYER (first-person — applies on top of the camera style above): the camera IS a person present in the scene, and the subjects react to it AS the viewer. They make direct eye contact with the lens, can reach toward or touch the camera, and may address the viewer directly in dialogue. The footage carries handheld unsteadiness — breathing motion, slight sway, the natural movement of someone holding the view. Keep the chosen style's trajectory and energy, but render it first-person, lightly shaky, and ACKNOWLEDGED by the subjects. In image-to-video, frame as if seen through the holder's own eyes; never draw a third-person operator or a disembodied arm unless the action calls for the viewer's hand reaching into frame."""

_EXPLICIT_KEYWORDS = {
    "fuck","fucked","fucking","cock","dick","pussy","ass","anal","blowjob","suck",
    "cum","orgasm","sex","naked","nude","strip","penetrat","thrust","moan","nipple",
    "breast","boob","tit","clit","vagina","penis","erect","horny","slutty",
    "dominant","bdsm","hardcore","explicit","nsfw","adult","erotic","xxx",
    "dirty talk","daddy","slut","whore","filthy","degrad"
}

# Word-boundary stem match: "thrust" → matches "thrusting"; "\bass" will NOT
# match "passion"/"grass" (no boundary mid-word). Longest stems first so the
# alternation is greedy where it overlaps.
_EXPLICIT_PATTERN = re.compile(
    r"\b(" + "|".join(sorted(_EXPLICIT_KEYWORDS, key=len, reverse=True)) + r")",
    re.IGNORECASE,
)

def _is_explicit(user_intent: str) -> bool:
    return bool(_EXPLICIT_PATTERN.search(user_intent or ""))


def build_system_prompt(mode, shot_type, dialogue, duration_s, fps, frame_count, lora_triggers, user_intent="", pov=False):
    camera_style = CAMERA_STYLE_INSTRUCTIONS.get(shot_type, CAMERA_STYLE_INSTRUCTIONS["LLM DECIDES"])
    if pov:
        camera_style = camera_style + "\n\n" + POV_LAYER
    lora_txt     = f"Inject these trigger words verbatim where natural: {lora_triggers}" if lora_triggers.strip() else "No LoRA triggers."
    beat_sched   = _beat_schedule(duration_s)
    explicit     = _is_explicit(user_intent)

    if not dialogue:
        vocal_block = BEAT_VOCAL_EXPLICIT_OFF if explicit else BEAT_VOCAL_CLEAN_OFF
    else:
        vocal_block = BEAT_VOCAL_EXPLICIT_ON if explicit else BEAT_VOCAL_CLEAN_ON

    base = SYSTEM_PROMPT_T2V if mode == "t2v" else SYSTEM_PROMPT_I2V

    camera_grammar = CAMERA_GRAMMAR_STATIC if shot_type in NO_MOTION_STYLES else CAMERA_GRAMMAR_MOTION

    return (base
            .replace("{CAMERA_GRAMMAR}",   camera_grammar)
            .replace("{CAMERA_STYLE}",     camera_style)
            .replace("{BEAT_VOCAL_BLOCK}", vocal_block)
            .replace("{BEAT_SCHEDULE}",    beat_sched)
            .replace("{DURATION}",         str(int(duration_s)))
            .replace("{FPS}",              str(fps))
            .replace("{FRAME_COUNT}",      str(frame_count))
            .replace("{LORA_TRIGGERS}",    lora_txt))


def suggest_ltx_resolution(width, height):
    def score(tw, th):
        # Aspect ratio match is paramount — weight it heavily
        rd = abs(width/height - tw/th) * 10.0
        # Prefer resolutions closer in total pixels but don't penalise heavily
        pd = abs(width*height - tw*th) / (width*height) * 0.5
        # Prefer larger resolutions over smaller (don't unnecessarily downscale)
        size_penalty = max(0, (width*height - tw*th)) / (width*height) * 2.0
        return rd + pd + size_penalty
    return min(LTX_VALID_RESOLUTIONS, key=lambda r: score(r[0], r[1]))


def make_black_tensor(w, h) -> torch.Tensor:
    """Create a black image tensor at exact dimensions."""
    return torch.zeros(1, h, w, 3, dtype=torch.float32)


def base64_to_tensor(b64_str: str) -> torch.Tensor:
    from PIL import Image
    if b64_str.startswith("data:"):
        b64_str = b64_str.split(",", 1)[1]
    img_bytes = base64.b64decode(b64_str)
    pil_img   = Image.open(BytesIO(img_bytes)).convert("RGB")
    arr       = np.array(pil_img).astype(np.float32) / 255.0
    return torch.from_numpy(arr).unsqueeze(0)


# ── Node ──────────────────────────────────────────────────────────────────────
class CinematicPromptLD:

    _llama_process = None

    SHOT_TYPES = ["LLM DECIDES","STATIC","CINEMATIC","INTIMATE","HANDHELD","LOCKED OFF",
                  "TRACKING","SLOW PUSH IN","ACTION CAM","DRONE / AERIAL","SURVEILLANCE","JUMPCUT"]

    @classmethod
    def INPUT_TYPES(cls):
        gguf_files   = ["None"]
        mmproj_files = ["None (text-only)"]
        if os.path.isdir(MODELS_DIR):
            for f in sorted(os.listdir(MODELS_DIR)):
                fl = f.lower()
                if fl.endswith(".gguf"):
                    if "mmproj" in fl or "clip" in fl:
                        mmproj_files.append(f)
                    else:
                        gguf_files.append(f)

        return {
            "required": {
                "duration_s":       ("FLOAT",    {"default": 5.0, "min": 1.0, "max": 60.0, "step": 0.5, "forceInput": True}),
                "fps":              ("INT",       {"default": 24,  "min": 1,   "max": 60,   "forceInput": True}),
                "model_file":       (gguf_files,),
                "mmproj_file":      (mmproj_files,),
                "shot_type":        (cls.SHOT_TYPES,),
                "dialogue":         ("BOOLEAN",  {"default": False}),
                "pov":              ("BOOLEAN",  {"default": False}),
                "user_intent":      ("STRING",    {"multiline": True,  "default": ""}),
                "lora_triggers":    ("STRING",    {"multiline": False, "default": ""}),
                "confirmed_prompt": ("STRING",    {"multiline": True,  "default": ""}),
                "image_b64":        ("STRING",    {"multiline": False, "default": ""}),
                "res_scale":        ("FLOAT",     {"default": 1.0, "min": 0.1, "max": 1.0, "step": 0.01}),
                "video_mode":       (["i2v","t2v"],),
                "t2v_orientation":  (list(T2V_ORIENTATIONS.keys()),),
            },
            # image_b64, res_scale, video_mode, t2v_orientation
            # live in required (no pins) — JS hides their widget bodies
            # optional entries create dots; required STRING/FLOAT/combo do not
            "hidden": {"unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES  = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES  = ("image", "prompt", "negative")
    FUNCTION      = "run"
    CATEGORY      = "LoRa-Daddy/Prompt"
    OUTPUT_NODE   = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("nan")

    def run(self, model_file, mmproj_file, shot_type, dialogue, duration_s, fps,
            user_intent, lora_triggers, confirmed_prompt, image_b64, pov=False,
            res_scale=1.0, video_mode="i2v", t2v_orientation="Portrait 9:16  (1088×1920)", unique_id=None):

        if not confirmed_prompt.strip():
            raise ValueError("[CinematicPromptLD] No confirmed prompt. Generate and confirm in the UI first.")

        fps_int     = int(fps)
        raw_frames  = round(duration_s * fps_int)
        frame_count = ((raw_frames - 1) // 8) * 8 + 1

        import torch.nn.functional as F

        def resize_to_ltx(b64, out_w, out_h):
            """Resize a base64 image to exact LTX dims, aspect-ratio preserving with black pad."""
            t = base64_to_tensor(b64)
            w, h = t.shape[2], t.shape[1]
            scale = min(out_w / w, out_h / h)
            fw = max(2, round(w * scale) // 2 * 2)
            fh = max(2, round(h * scale) // 2 * 2)
            r = F.interpolate(t.permute(0,3,1,2), size=(fh,fw), mode="bicubic", align_corners=False).clamp(0,1)
            pt = (out_h - fh) // 2
            pb = out_h - fh - pt
            pl = (out_w - fw) // 2
            pr = out_w - fw - pl
            return F.pad(r, (pl,pr,pt,pb), value=0.0).permute(0,2,3,1)

        def build_ladder(base_w, base_h):
            """Step 0 = exact raw input dimensions (no rounding).
            Subsequent steps reduce the long side by 32, both dims rounded to nearest 32."""
            is_portrait = base_h > base_w
            long_side   = max(base_w, base_h)
            ratio       = min(base_w, base_h) / long_side  # short/long
            # Step 0: exact input, no rounding
            ladder = [(base_w, base_h)]
            ls = long_side - 32
            while ls >= 256:
                ls_r = (round(ls) // 32) * 32
                ss_r = max(32, (round(ls_r * ratio) // 32) * 32)
                entry = (ss_r, ls_r) if is_portrait else (ls_r, ss_r)
                if ladder[-1] != entry:
                    ladder.append(entry)
                ls -= 32
            return ladder

        if video_mode == "t2v":
            seed_w, seed_h = T2V_ORIENTATIONS.get(t2v_orientation, (1088, 1920))
            ladder   = build_ladder(seed_w, seed_h)
            step_max = max(1, len(ladder) - 1)
            step_idx = min(round((1.0 - res_scale) * step_max), step_max)
            out_w, out_h = ladder[step_idx]
            first_out = make_black_tensor(out_w, out_h)
        else:
            if not image_b64.strip():
                raise ValueError("[CinematicPromptLD] I2V mode: no image uploaded.")
            t        = base64_to_tensor(image_b64)
            ladder   = build_ladder(t.shape[2], t.shape[1])
            step_max = max(1, len(ladder) - 1)
            step_idx = min(round((1.0 - res_scale) * step_max), step_max)
            out_w, out_h = ladder[step_idx]
            first_out = resize_to_ltx(image_b64, out_w, out_h)

        negative = build_negative_prompt(shot_type)
        print(f"[CinematicPromptLD] {video_mode.upper()} → {out_w}×{out_h} | shot={shot_type}")
        return (first_out, confirmed_prompt.strip(), negative)

    @classmethod
    def ensure_llama(cls, model_file, mmproj_file):
        if cls._check_health(): return "already_running"
        model_path = os.path.join(MODELS_DIR, model_file)
        if not os.path.isfile(LLAMA_EXE):   return f"error:llama-server not found at {LLAMA_EXE}"
        if not os.path.isfile(model_path):  return f"error:Model not found at {model_path}"
        cmd = [LLAMA_EXE,"-m",model_path,"-ngl","99","--ctx-size","8192","--flash-attn","on","--reasoning-budget","0","--port","8080"]
        if mmproj_file and mmproj_file != "None (text-only)":
            mp = os.path.join(MODELS_DIR, mmproj_file)
            if not os.path.isfile(mp): return f"error:mmproj not found at {mp}"
            cmd += ["--mmproj", mp]
        import sys as _sys2
        _popen_kwargs = {"creationflags": 0x00000200} if _sys2.platform == "win32" else {"start_new_session": True}
        cls._llama_process = subprocess.Popen(cmd, **_popen_kwargs)
        for _ in range(60):
            time.sleep(2)
            if cls._check_health(): return "started"
        return "error:health check timed out"

    @classmethod
    def call_llama(cls, system, user_content, duration_s=10):
        # Scale token budget with beat count. Each beat now carries an extra
        # Camera line plus (often) a verbose vocal block, so give real headroom
        # to avoid mid-beat truncation on longer / dialogue-heavy clips.
        n_beats    = max(1, round(duration_s / 6))
        max_tokens = max(768, 256 + n_beats * 256)
        max_tokens = round(max_tokens / 128) * 128
        payload = {"model":"local","max_tokens":max_tokens,"temperature":0.85,
                   "messages":[{"role":"system","content":system},{"role":"user","content":user_content}]}
        data = json.dumps(payload).encode("utf-8")
        req  = urllib.request.Request(f"{LLAMA_SERVER_URL}/v1/chat/completions",data=data,
                   headers={"Content-Type":"application/json"},method="POST")
        try:
            with urllib.request.urlopen(req,timeout=180) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            content = "".join(b.get("message",{}).get("content","") for b in result.get("choices",[])).strip()
            return re.sub(r"<think>.*?</think>","",content,flags=re.DOTALL).strip() or "⚠️ Empty response."
        except Exception as e:
            return f"❌ {e}"

    @classmethod
    def kill_llama(cls):
        import sys as _sys3
        if _sys3.platform == "win32":
            for name in ["llama-server.exe", "llama-server"]:
                try: subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True, timeout=10)
                except: pass
        else:
            for name in ["llama-server"]:
                try: subprocess.run(["pkill", "-f", name], capture_output=True, timeout=10)
                except: pass
        if cls._llama_process:
            try: cls._llama_process.kill()
            except: pass
            cls._llama_process = None

    @classmethod
    def _check_health(cls):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{LLAMA_SERVER_URL}/health"),timeout=3) as r:
                return r.status == 200
        except: return False


# ── API Routes ────────────────────────────────────────────────────────────────
try:
    from aiohttp import web
    from server import PromptServer

    @PromptServer.instance.routes.post("/cinematic_prompt_ld/generate")
    async def api_generate(request):
        try: body = await request.json()
        except: return web.json_response({"error":"Invalid JSON"},status=400)

        model_file    = body.get("model_file","None")
        mmproj_file   = body.get("mmproj_file","None (text-only)")
        shot_type     = body.get("shot_type","LLM DECIDES")
        dialogue      = body.get("dialogue",False)
        pov           = body.get("pov",False)
        duration_s    = float(body.get("duration_s",5))
        fps           = int(body.get("fps",24))
        user_intent   = body.get("user_intent","").strip()
        lora_triggers = body.get("lora_triggers","").strip()
        image_b64     = body.get("image_b64","")
        video_mode    = body.get("video_mode","i2v")

        if model_file == "None": return web.json_response({"error":"No model selected"},status=400)
        if video_mode == "i2v" and not image_b64: return web.json_response({"error":"No image provided"},status=400)

        # ── Flush ComfyUI RAM/VRAM before handing GPU to llama-server ────────
        try:
            import comfy.model_management as _mm
            _mm.unload_all_models()
            _mm.soft_empty_cache()
            print("[CinematicPromptLD] ComfyUI models unloaded.")
        except Exception as e:
            print(f"[CinematicPromptLD] model_management flush skipped: {e}")
        try:
            import gc
            gc.collect()
        except Exception:
            pass
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
                free, total = torch.cuda.mem_get_info()
                print(f"[CinematicPromptLD] VRAM after flush — free: {free/1024**3:.1f} GB / {total/1024**3:.1f} GB")
        except Exception as e:
            print(f"[CinematicPromptLD] CUDA flush skipped: {e}")
        import asyncio
        await asyncio.sleep(1.0)
        # ─────────────────────────────────────────────────────────────────────

        status = CinematicPromptLD.ensure_llama(model_file, mmproj_file)
        if status.startswith("error:"): return web.json_response({"error":status[6:]},status=500)

        raw_frames  = round(duration_s * fps)
        frame_count = ((raw_frames - 1) // 8) * 8 + 1

        system = build_system_prompt(video_mode, shot_type, dialogue, duration_s, fps, frame_count, lora_triggers, user_intent, pov)

        has_vision = (mmproj_file != "None (text-only)")
        user_content = []
        if has_vision and image_b64:
            b64 = image_b64.split(",",1)[1] if image_b64.startswith("data:") else image_b64
            user_content.append({"type":"image_url","image_url":{"url":f"data:image/jpeg;base64,{b64}"}})

        intent_text = user_intent if user_intent else "Continue naturally from the scene."
        user_content.append({"type":"text","text": intent_text})

        result = CinematicPromptLD.call_llama(system, user_content, duration_s)
        return web.json_response({"prompt":result})

    @PromptServer.instance.routes.post("/cinematic_prompt_ld/kill")
    async def api_kill(request):
        CinematicPromptLD.kill_llama()
        return web.json_response({"status":"killed"})

    print("[CinematicPromptLD] API routes registered.")
except Exception as e:
    print(f"[CinematicPromptLD] Warning: Could not register API routes: {e}")


NODE_CLASS_MAPPINGS       = {"CinematicPromptLD": CinematicPromptLD}
NODE_DISPLAY_NAME_MAPPINGS = {"CinematicPromptLD": "🎬 Cinematic Prompt LD"}
