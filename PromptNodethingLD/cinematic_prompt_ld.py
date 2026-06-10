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

v3 — streaming + refine overhaul:
  • /generate_stream — SSE endpoint. Tokens stream to the UI live; status
    events report each phase (VRAM flush → boot countdown → generating).
  • Async llama boot (ensure_llama_async): the old sync boot blocked the
    aiohttp event loop for up to 120s and froze the WHOLE ComfyUI server.
    Now it awaits, and the UI gets a live "Booting model... Ns" ticker.
  • REFINE: multi-turn. The previous prompt goes back as an assistant turn
    plus a user instruction ("make beat 2 rougher") — Gemma revises in place
    instead of regenerating from scratch.
  • Client disconnect (Stop button) closes the upstream llama connection,
    which cancels generation server-side. No orphaned decodes.
  • <think> tags filtered statefully mid-stream (belt and braces — the
    reasoning budget is 0 anyway).
  • /generate kept as the non-streaming fallback.

v3.1 — camera ENFORCEMENT layer (presets stop being suggestions):
  • CHOREOGRAPHY PRE-PASS: a small JSON-forced call (temp 0.4) makes the LLM
    COMMIT to a per-beat camera plan (move · position · pace from a per-style
    palette) BEFORE writing prose. The plan is injected into the main system
    prompt as locked data — decide-then-write, which kills the "every style
    collapses into a slow dolly-in" drift. Deterministic fallback plan if the
    JSON pass fails, so the main pass always runs against a locked plan.
  • LINT → AUTO-REPAIR: deterministic regex checks on the finished prompt —
    teleport words, banned hype words, per-beat camera restatement (motion
    styles), lens motion leaking into STATIC styles. Violations go back as a
    surgical one-retry repair turn ("fix ONLY these"). Rules are now checked,
    not requested.
  • PER-STYLE NEGATIVES: each camera style ADDS negatives that kill its
    failure mode (STATIC adds "camera movement, dolly, panning..."). This
    signal reaches LTX conditioning directly — it never passes through the
    LLM at all.

v4 — JUMPCUT montage mode + LTX-2.3 doc-aligned adherence:
  • JUMPCUT: every beat IS a cut. Beat 1 establishes; every later beat opens
    with 'The scene suddenly jump cuts to ...' — different framing/scene of
    the same subjects, detail inserts, and bounce-backs (kiss -> hands ->
    kiss). Choreography plan becomes a literal cut list on the filmstrip.
    Lint enforces a cut per beat; the teleport-word ban is lifted for cut
    phrases only.
  • Adherence rules from the LTX-2.3 prompting docs baked into the system
    prompt: ~200-word budget (lint-enforced at 240), main action FIRST in
    each beat, one action per beat, literal chronological mechanics, explicit
    light source + direction, no contradictory motion signals.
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
LLAMA_EXE        = r"C:\llama\llama-server.exe"
MODELS_DIR       = r"C:\models"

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
  GOOD:  "...the shot tracks left with her, the frame riding alongside."
  GOOD:  "...the camera cranes up and back, the bodies dropping away below."
  BAD:   a separate "Camera:" line  (model treats it as background text)
  BAD:   stating the whole move once at the top  (model forgets it by the second beat)

The palette to draw from (prefer the LTX-native terms in CAPS — they parse most reliably):
  POSITION — eye-level · low angle · high angle · overhead · over-the-shoulder · tight close on [feature] · wide · macro extreme close-up
  MOVEMENT — DOLLY IN · DOLLY OUT · DOLLY LEFT · DOLLY RIGHT · JIB UP · JIB DOWN · ORBIT · push in · pull out · pan · tilt · track with the subject · rack focus · hold
  PACE — imperceptible drift · slow glide · steady · building · slow and continuous

EXECUTE THE MOVE THE STYLE BELOW CALLS FOR — that specific move is the trajectory, not a generic push-in. A tracking style tracks; a crane style cranes; an orbit style arcs. Do NOT quietly collapse every style into a slow dolly-in: match the actual move named in the CAMERA STYLE.

ONE COHERENT TRAJECTORY across the clip. Commit to the style's move and let it progress beat to beat, restated inside each beat's prose so the signal never fades. Short clips cannot hold two unrelated moves — commit to the one the style names. (The only exception is a style that explicitly calls for a cut or a two-phase move — follow what that style says.)

CONTINUITY (smooth-motion styles): the lens physically travels — it never teleports. You CANNOT jump from a medium shot to an extreme close-up between beats; that is an accidental jumpcut. To get tighter, the framing dollies in within the prose; it does not snap there. (A style that explicitly calls for a hard cut overrides this — see its instruction.)

RESTATE THE MOTION EVERY BEAT: because the camera lives in the prose, each beat must mention where the framing now is and how it is still moving ("the frame, closer now, keeps pressing in...", "the track continues left as..."). Do not assume an earlier camera mention still carries — it does not.

PLAUSIBILITY: the move must physically fit the framing and the space. On a TIGHT intimate shot the lens only changes DISTANCE (dolly in/out) — it does not orbit or find new vantages, which warps the subject. On a WIDER shot with room around the subject, lateral/vertical/arcing moves are fine and the style may call for them. Match the move's ambition to how much space the frame has."""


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

NO SUDDEN / INSTANT MOTION (this model is weak at it): it can do FAST, it cannot do INSTANT. Never use teleport words — "snaps", "suddenly", "instantly", "jerks", "in a flash", "whips", "all at once" — for SUBJECT or CAMERA MOTION. (Sole exception: when the camera style requires jump-cut language, the cut phrase 'the scene suddenly jump cuts to' is allowed — the ban still applies to all motion.) Give every movement a direction and a path so the model can travel along it:
   "her head snaps back"       ->  "her head rocks back hard"
   "she suddenly opens wide"   ->  "her mouth pulls open wide"
   "he jerks her toward him"   ->  "he pulls her toward him fast"
A movement always travels from A to B over the beat — fast and continuous, never instant. If a moment is meant to be a hard instant hit (a true shock cut), that is a JUMPCUT, not smooth motion — only use it if the JUMPCUT style is on.

ADHERENCE (how LTX-2.3 actually reads this prompt — follow exactly):
- Every word competes for attention across BOTH the video and audio paths. The [Xs-Xs] time blocks reset that attention per beat — so the budget is PER BEAT, not global: keep each beat to ~60-90 words (main action + essentials), and the Characters/Setting block to ~50. Long clips grow by adding beats, never by fattening beats.
- Inside each beat: the single MAIN ACTION sentence comes FIRST, then motion mechanics, then framing/camera. One main action per beat, never several stacked.
- Write what the lens physically sees, chronologically, in the order it happens. Literal mechanics only — the model parses "she shifts her weight to her left foot", it cannot parse "she moves gracefully".
- Name the light source and its direction once in the Setting line ("warm window light from the left", "harsh midday sun overhead") — never just "nice lighting".
- Never send contradictory motion signals (fast action + slow motion, static frame + tracking). One subject, one action, one camera behaviour per beat.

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

NO SUDDEN / INSTANT MOTION (this model is weak at it): it can do FAST, it cannot do INSTANT. Never use teleport words — "snaps", "suddenly", "instantly", "jerks", "in a flash", "whips", "all at once" — for SUBJECT or CAMERA MOTION. (Sole exception: when the camera style requires jump-cut language, the cut phrase 'the scene suddenly jump cuts to' is allowed — the ban still applies to all motion.) Give every movement a direction and a path so the model can travel along it:
   "her head snaps back"       ->  "her head rocks back hard"
   "she suddenly opens wide"   ->  "her mouth pulls open wide"
   "he jerks her toward him"   ->  "he pulls her toward him fast"
A movement always travels from A to B over the beat — fast and continuous, never instant. If a moment is meant to be a hard instant hit (a true shock cut), that is a JUMPCUT, not smooth motion — only use it if the JUMPCUT style is on.

ADHERENCE (how LTX-2.3 actually reads this prompt — follow exactly):
- Every word competes for attention across BOTH the video and audio paths. The [Xs-Xs] time blocks reset that attention per beat — so the budget is PER BEAT, not global: keep each beat to ~60-90 words (main action + essentials), and the Characters/Setting block to ~50. Long clips grow by adding beats, never by fattening beats.
- Inside each beat: the single MAIN ACTION sentence comes FIRST, then motion mechanics, then framing/camera. One main action per beat, never several stacked.
- Write what the lens physically sees, chronologically, in the order it happens. Literal mechanics only — the model parses "she shifts her weight to her left foot", it cannot parse "she moves gracefully".
- Name the light source and its direction once in the Setting line ("warm window light from the left", "harsh midday sun overhead") — never just "nice lighting".
- Never send contradictory motion signals (fast action + slow motion, static frame + tracking). One subject, one action, one camera behaviour per beat.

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

    "SURVEILLANCE":   "Security-feed grammar in TWO modes within the clip. MODE 1 (most of the clip): a slow, clinical creep-zoom — the frame drifts in or slightly reframes at a cold, mechanical, unhurried pace, like a CCTV camera slowly zooming. Elevated, wide-ish, detached. The subjects are UNAWARE they are watched: natural, unperformed, caught-not-presented behaviour; any dialogue is ambient and overheard, never addressed. MODE 2 (once, at the charged moment): a HARD CUT straight to a tight shot of the face/detail — instant, like a security system auto-switching feeds — hold it a beat, then it may cut back to the wide creep. This is the one place the smooth-motion rule is broken on purpose: state the cut in the prose ('the feed cuts hard to a tight shot of her face, then back to the slow wide zoom'). Cold and voyeuristic; the detachment is the point.",

    "ORBIT / ARC":    "A slow ARC around the subject — the camera sweeps partway around them (roughly a quarter to a third of the way, NOT a full revolution), revealing the scene from a gradually changing angle as the action plays. Keep it SLOW and CONTINUOUS — a creeping arc, never a fast swing — and keep it PARTIAL: do not attempt a full 360, which warps. This works best with SPACE around the subject and in built-from-scratch scenes; if the framing is tight or boxed-in, narrow the arc to a small angular drift rather than forcing a wide sweep. Restate the arc each beat ('the camera keeps arcing slowly around them, the angle opening onto...'). The new angle is the appeal — let the changing vantage reveal a different side of the action as it goes.",

    "CRANE / JIB":    "A vertical crane move — the camera rises (JIB UP) or descends (JIB DOWN) across the clip, woven into the prose. Rising pulls up and back so the subjects drop away below into their surroundings; descending drops down onto them from above. Slow and continuous, restated each beat. Best with some headroom/space in frame; the vertical travel is the move, paired optionally with a slight push or pull. Gives scale and a sense of the scene opening up or closing in from above.",

    "PULL OUT / REVEAL": "One continuous slow pull-OUT across the clip — the opposite of a push-in. Open TIGHT (close on a face or detail) and draw steadily back to reveal more of the body, the second person, or the wider scene by the end. The reveal is the point: something not visible at the start comes into frame as the camera retreats. Restate the pull each beat ('the frame keeps drawing back, now showing...'). The performance can stay intense while the context widens around it — intimacy opening into the full picture.",

    "JUMPCUT":        "MONTAGE MODE — EXCEPTION TO CONTINUITY. In this style EVERY BEAT IS A JUMP CUT. Beat 1 establishes the first scene normally. Every beat after that MUST open with the exact phrase 'The scene suddenly jump cuts to' — this is the one place 'suddenly' is required; the teleport-word ban applies to subject motion only, never to these cut phrases. Each cut lands on a DIFFERENT framing or different scene of the SAME subjects: a detail insert (their hands touching, lips, eyes), a new angle, a different location, or BACK to an earlier scene — bouncing between two scenes (kiss -> hands -> kiss) is encouraged; that rhythm is the aesthetic. After each cut, re-anchor with minimal re-description ('the same woman', 'the same couple') then framing then the ONE action inside that cut. Inside a beat the camera holds — all the energy is in the cuts. Structure of every beat after the first: cut phrase -> minimal subject re-anchor -> framing -> action -> sound.",
}

# Styles that must use the STATIC grammar variant (no camera movement).
# SURVEILLANCE is NOT here anymore — it now creep-zooms and hard-cuts, so it
# needs the MOTION grammar (with its cut-exception clause).
NO_MOTION_STYLES = {"STATIC", "LOCKED OFF"}


# ── v3.1 — Camera ENFORCEMENT layer ───────────────────────────────────────────
# The style instruction above is what the LLM is ASKED to do. Everything below
# is what it is MADE to do: a locked per-beat plan it must follow, lint rules
# its output is checked against, and negatives that reach LTX without ever
# passing through the LLM.

CAMERA_POSITIONS = ["eye-level","low angle","high angle","overhead","over-the-shoulder",
                    "medium","tight close-up","wide","macro extreme close-up"]
CAMERA_PACES     = ["imperceptible drift","slow glide","steady","building","fast and continuous"]

# Per-style move palettes the choreography pass may pick from. Single-entry
# palettes (INTIMATE, SLOW PUSH IN...) still gain from the plan: the LLM
# commits to the POSITION/PACE progression beat by beat.
CAMERA_MOVE_PALETTES = {
    "LLM DECIDES":       ["dolly in","dolly out","dolly left","dolly right","jib up","jib down",
                          "orbit (partial arc)","track with subject","push in","pull out","hold","rack focus"],
    "CINEMATIC":         ["push in","dolly in","dolly left","dolly right","jib up","pull out","hold"],
    "INTIMATE":          ["dolly in"],
    "HANDHELD":          ["handheld drift","handheld reframe","handheld push in","handheld track with subject"],
    "TRACKING":          ["track left","track right","tracking push","ride-along"],
    "SLOW PUSH IN":      ["push in"],
    "PULL OUT / REVEAL": ["dolly out"],
    "ORBIT / ARC":       ["orbit (partial arc)"],
    "CRANE / JIB":       ["jib up","jib down"],
    "ACTION CAM":        ["in-the-action shake","push into contact","track with subject","bucking reframe"],
    "DRONE / AERIAL":    ["aerial drift","aerial descend","aerial orbit"],
    "SURVEILLANCE":      ["slow creep-zoom","hard cut to tight shot","cut back to wide creep"],
    "JUMPCUT":           ["establish (no cut)","jump cut to detail insert","jump cut to new angle","jump cut to different scene","jump cut back to previous scene"],
}

# Negatives ADDED per style — these go into LTX conditioning directly. The LLM
# never sees them and cannot drop them. Tune freely; short CLIP-friendly terms.
STYLE_NEGATIVES_ADD = {
    "STATIC":            ["camera movement","camera shake","dolly","panning","zooming","handheld"],
    "LOCKED OFF":        ["camera movement","camera shake","dolly","panning","zooming","handheld"],
    "INTIMATE":          ["camera pulling back","zoom out"],
    "SLOW PUSH IN":      ["camera pulling back","zoom out"],
    "PULL OUT / REVEAL": ["zoom in"],
    "TRACKING":          ["static camera","locked-off camera"],
}

def _default_plan(shot_type, duration_s):
    """Deterministic fallback choreography — used when the JSON plan pass
    fails or is disabled, so the main pass ALWAYS runs against a locked plan."""
    n = max(1, round(duration_s / 6)); beat = duration_s / n
    moves = CAMERA_MOVE_PALETTES.get(shot_type) or CAMERA_MOVE_PALETTES["LLM DECIDES"]
    if shot_type == "JUMPCUT":
        # beat 1 establishes; then bounce insert <-> cut-back (kiss -> hands -> kiss)
        seq = ["establish (no cut)"] + ["jump cut to detail insert","jump cut back to previous scene"]*n
        moves = seq[:max(1,n)] if n>1 else ["establish (no cut)"]
    tighten = shot_type in ("INTIMATE","SLOW PUSH IN")
    pos_arc = ["medium","tight close-up","macro extreme close-up"]
    out = []
    for i in range(n):
        t0 = round(i*beat); t1 = round((i+1)*beat)
        mv = moves[i] if shot_type == "JUMPCUT" and i < len(moves) else (moves[i % len(moves)] if len(moves) > 1 else moves[0])
        if tighten:
            pos = pos_arc[min(i * len(pos_arc) // max(1, n), len(pos_arc)-1)]
        else:
            pos = "eye-level"
        pace = "slow glide" if i == 0 else ("building" if i < n-1 else "steady")
        out.append({"t0":t0,"t1":t1,"move":mv,"position":pos,"pace":pace})
    return out

def _plan_text(plan):
    lines = ["CAMERA PLAN — LOCKED. This exact choreography was decided for this clip. "
             "Weave each beat's move into THAT beat's prose; do not substitute, merge, or skip a move:"]
    for i, b in enumerate(plan):
        lines.append(f"  Beat {i+1} ({b['t0']}–{b['t1']}s): {str(b['move']).upper()} · {b['position']} · {b['pace']}")
    return "\n".join(lines)


# ── v3.1 — Lint rules (deterministic, applied to the finished prompt) ─────────
_TELEPORT_RE  = re.compile(r"\b(snaps?|suddenly|instantly|jerks?|whips?)\b|\bin a flash\b|\ball at once\b", re.IGNORECASE)
_HYPE_RE      = re.compile(r"\b(beautiful|gorgeous|stunning|amazing|wonderful|perfect|ethereal|exquisite|breathtaking|tapestry|palpable)\b", re.IGNORECASE)
_BEAT_MARK_RE = re.compile(r"\[\s*\d+(?:\.\d+)?\s*s?\s*[–\-—~]\s*\d+(?:\.\d+)?\s*s\s*\]")
_CAM_WORD_RE  = re.compile(r"\b(camera|fram(?:e|ing)|shot|lens|feed|dollies|dolly|tracks?|tracking|orbits?|jib|crane|push(?:es)?|pulls?|pans?|panning|arc(?:s|ing)?|zoom\w*|creep\w*|cuts?)\b", re.IGNORECASE)
# Lens-motion-in-STATIC check: motion verb within ~60 chars of a camera noun
# (either order), so "she tilts her head" never false-positives.
_STATIC_MOTION_RE = re.compile(
    r"\b(camera|framing|frame|shot|lens|feed)\b[^.\n]{0,60}\b(dollies|dolly|pans|panning|tilts|orbits?|pushes|pulls|zooms?|cranes?|jibs?|tracks|drifts|sways|shakes)\b"
    r"|\b(dollies|pans|panning|orbits?|zooms?|cranes?|jibs?)\b[^.\n]{0,60}\b(camera|framing|frame|shot|lens|feed)\b",
    re.IGNORECASE)

_CUT_PHRASE_RE = re.compile(r"\bjump\s*cuts?\b", re.IGNORECASE)

def lint_prompt(text, shot_type):
    """Returns a list of human-readable violations. Empty list = clean."""
    v = []
    if shot_type == "JUMPCUT":
        # cuts ARE the aesthetic — 'suddenly' is required at cut points, so the
        # teleport ban is off. Instead: every beat after the first must cut.
        bodies_jc = _BEAT_MARK_RE.split(text)[1:]
        missing_cut = [i+1 for i, b in enumerate(bodies_jc) if i > 0 and not _CUT_PHRASE_RE.search(b)]
        if missing_cut:
            v.append(f"JUMPCUT style: beat(s) {', '.join(str(i) for i in missing_cut)} never jump cut — every beat after the first must open with 'The scene suddenly jump cuts to ...'")
    else:
        tel = sorted({m.group(0).lower() for m in _TELEPORT_RE.finditer(text)})
        if tel:
            v.append(f"banned instant-motion words used: {', '.join(tel)} — replace each with continuous A-to-B motion (e.g. 'snaps back' -> 'rocks back hard')")
    # Word budget scales with beat count — the LTX ~200-word guidance is
    # calibrated for short single-shot clips; beat-structured prompts reset
    # attention per time block. Catch runaway bloat, not honest length.
    bodies_wc = _BEAT_MARK_RE.split(text)[1:]
    n_b = max(1, len(bodies_wc))
    budget = 120 + 95 * n_b          # 1 beat ≈ 215w, 3 ≈ 405w, 5 ≈ 595w
    words = len(text.split())
    if words > budget:
        v.append(f"prompt is {words} words for {n_b} beat(s) (budget ~{budget}) — trim filler; keep each beat to its main action plus essentials")
    fat = [(i+1, len(b.split())) for i, b in enumerate(bodies_wc) if len(b.split()) > 130]
    if fat:
        v.append("overlong beat(s): " + ", ".join(f"beat {i} ({w}w)" for i, w in fat) +
                 " — one main action per beat; compress each to ~60-90 words")
    hype = sorted({m.group(0).lower() for m in _HYPE_RE.finditer(text)})
    if hype:
        v.append(f"banned empty-hype words used: {', '.join(hype)} — replace with physical specificity")
    bodies = _BEAT_MARK_RE.split(text)[1:]   # text after each beat marker
    if bodies:
        if shot_type in NO_MOTION_STYLES:
            if _STATIC_MOTION_RE.search(text):
                v.append("camera/lens movement is described but the style is a fixed-frame style — remove ALL lens motion; restate that the frame holds static in every beat")
        else:
            missing = [i+1 for i, b in enumerate(bodies) if not _CAM_WORD_RE.search(b)]
            if missing:
                pl = "beat " + ", ".join(str(i) for i in missing) if len(missing) == 1 else "beats " + ", ".join(str(i) for i in missing)
                v.append(f"{pl} never restate(s) the camera/framing — weave where the frame now sits and how it is still moving into that beat's prose")
    return v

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
    # Deliberately-slow styles — don't fight them with "slow-motion".
    SLOW_STYLES = {"INTIMATE", "SLOW PUSH IN", "SURVEILLANCE",
                   "ORBIT / ARC", "CRANE / JIB", "PULL OUT / REVEAL"}
    if shot_type in SLOW_STYLES:
        drop |= {"slow-motion"}
    # Deliberately-unsteady styles — "shaky camera" in the negative would fight
    # the intended look, so drop it for these.
    SHAKY_STYLES = {"HANDHELD", "ACTION CAM"}
    if shot_type in SHAKY_STYLES:
        drop |= {"shaky camera"}
    out = [t for t in terms if t not in drop]
    # v3.1 — per-style additive negatives: the enforcement signal that reaches
    # LTX conditioning directly, without ever passing through the LLM.
    for extra in STYLE_NEGATIVES_ADD.get(shot_type, []):
        if extra not in out:
            out.append(extra)
    return ", ".join(out)


# ── POV toggle — layers ON TOP of whichever camera style is selected ──────────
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


def build_system_prompt(mode, shot_type, dialogue, duration_s, fps, frame_count, lora_triggers, user_intent="", pov=False, camera_plan=""):
    camera_style = CAMERA_STYLE_INSTRUCTIONS.get(shot_type, CAMERA_STYLE_INSTRUCTIONS["LLM DECIDES"])
    if camera_plan:
        # v3.1 — the choreography pass already committed to a trajectory.
        # It rides directly under the style so the prose pass executes it
        # as locked data rather than re-deciding.
        camera_style = camera_style + "\n\n" + camera_plan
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
                  "TRACKING","SLOW PUSH IN","PULL OUT / REVEAL","ORBIT / ARC","CRANE / JIB",
                  "ACTION CAM","DRONE / AERIAL","SURVEILLANCE","JUMPCUT"]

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
                "image_filename":   ("STRING",    {"multiline": False, "default": ""}),
                "native_w":         ("INT",       {"default": 0, "min": 0, "max": 16384}),
                "native_h":         ("INT",       {"default": 0, "min": 0, "max": 16384}),
                "res_scale":        ("FLOAT",     {"default": 1.0, "min": 0.1, "max": 1.5, "step": 0.01}),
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
            image_filename="", native_w=0, native_h=0,
            res_scale=1.0, video_mode="i2v", t2v_orientation="Portrait 9:16  (1088×1920)", unique_id=None):

        if not confirmed_prompt.strip():
            raise ValueError("[CinematicPromptLD] No confirmed prompt. Generate and confirm in the UI first.")

        fps_int     = int(fps)
        raw_frames  = round(duration_s * fps_int)
        frame_count = ((raw_frames - 1) // 8) * 8 + 1

        import torch.nn.functional as F

        def resize_tensor_to(t, out_w, out_h):
            """Resize an image tensor (1,H,W,3) to exact dims, aspect-preserving, black pad."""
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

        def load_input_image_tensor(ref):
            """Load a full-res image from ComfyUI's input folder by 'subfolder/name'
            or 'name'. Returns a (1,H,W,3) float tensor, or None if not found."""
            from PIL import Image
            try:
                import folder_paths
                base = folder_paths.get_input_directory()
            except Exception:
                base = os.path.join(os.getcwd(), "input")
            ref = (ref or "").strip().replace("\\", "/")
            if not ref:
                return None
            path = os.path.join(base, *ref.split("/"))
            if not os.path.isfile(path):
                return None
            pil = Image.open(path).convert("RGB")
            arr = np.array(pil).astype(np.float32) / 255.0
            return torch.from_numpy(arr).unsqueeze(0)

        def build_ladder(base_w, base_h, max_upscale=1.5):
            """Returns (ladder, native_idx).
            ladder[native_idx] == exact raw input dims (native is king).
            Below native_idx: long side reduced by 32 per step (downscale).
            Above native_idx: long side increased by 32 per step up to
            max_upscale x the native long side (upscale — LTX can synthesise
            detail from the bigger conditioning target)."""
            is_portrait = base_h > base_w
            long_side   = max(base_w, base_h)
            ratio       = min(base_w, base_h) / long_side  # short/long

            def entry_for(ls_val):
                ls_r = max(32, (round(ls_val) // 32) * 32)
                ss_r = max(32, (round(ls_r * ratio) // 32) * 32)
                return (ss_r, ls_r) if is_portrait else (ls_r, ss_r)

            # Upscale steps (largest first), native, then downscale steps.
            up = []
            ls = long_side + 32
            top = long_side * max_upscale
            while ls <= top:
                e = entry_for(ls)
                if not up or up[0] != e:
                    up.insert(0, e)
                ls += 32

            native = (base_w, base_h)        # exact input, no rounding
            down = []
            ls = long_side - 32
            while ls >= 256:
                e = entry_for(ls)
                if (not down or down[-1] != e) and e != native:
                    down.append(e)
                ls -= 32

            ladder = up + [native] + down
            native_idx = len(up)
            return ladder, native_idx

        def pick_step(ladder, native_idx, res_scale):
            """res_scale 1.0 -> native. >1.0 walks up toward index 0 (upscale).
            <1.0 walks down toward the end (downscale). Anchored at native."""
            if res_scale >= 1.0:
                up_steps = native_idx                      # steps available above native
                frac = min(1.0, (res_scale - 1.0) / 0.5)   # 1.0..1.5 -> 0..1
                idx = native_idx - round(frac * up_steps)
            else:
                down_steps = (len(ladder) - 1) - native_idx
                frac = min(1.0, (1.0 - res_scale) / 0.9)   # 1.0..0.1 -> 0..1
                idx = native_idx + round(frac * down_steps)
            return max(0, min(idx, len(ladder) - 1))

        if video_mode == "t2v":
            seed_w, seed_h = T2V_ORIENTATIONS.get(t2v_orientation, (1088, 1920))
            ladder, native_idx = build_ladder(seed_w, seed_h)
            out_w, out_h = ladder[pick_step(ladder, native_idx, res_scale)]
            first_out = make_black_tensor(out_w, out_h)
        else:
            # Prefer the full-res image uploaded to disk (C1). Fall back to the
            # embedded thumbnail base64 if there's no filename (old workflows or
            # a failed upload).
            full_t = load_input_image_tensor(image_filename)
            if full_t is not None:
                cond_t = full_t
                # Native dims: trust the JS-captured values; if absent, read the
                # loaded image's own dims (also full-res, so still correct).
                base_w = native_w if native_w > 0 else full_t.shape[2]
                base_h = native_h if native_h > 0 else full_t.shape[1]
            else:
                if not image_b64.strip():
                    raise ValueError("[CinematicPromptLD] I2V mode: no image uploaded.")
                cond_t = base64_to_tensor(image_b64)
                # Thumbnail fallback — prefer the persisted native dims for the
                # ladder so the slider stays honest even though the pixels are the
                # low-res preview.
                base_w = native_w if native_w > 0 else cond_t.shape[2]
                base_h = native_h if native_h > 0 else cond_t.shape[1]

            ladder, native_idx = build_ladder(base_w, base_h)
            out_w, out_h = ladder[pick_step(ladder, native_idx, res_scale)]
            first_out = resize_tensor_to(cond_t, out_w, out_h)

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
        cls._llama_process = subprocess.Popen(cmd, creationflags=0x00000200)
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
        for name in ["llama-server.exe","llama-server"]:
            try: subprocess.run(["taskkill","/F","/IM",name],capture_output=True,timeout=10)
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

    # ── Async variants (v3) ──────────────────────────────────────────────────
    # The sync boot path sleeps inside an async route and freezes ComfyUI's
    # entire event loop while the model loads. These await instead, and the
    # boot generator yields status lines so the UI can show a live countdown.

    @classmethod
    async def _check_health_async(cls):
        try:
            import aiohttp
            timeout = aiohttp.ClientTimeout(total=3)
            async with aiohttp.ClientSession(timeout=timeout) as s:
                async with s.get(f"{LLAMA_SERVER_URL}/health") as r:
                    return r.status == 200
        except Exception:
            return False

    @classmethod
    async def ensure_llama_async(cls, model_file, mmproj_file):
        """Async generator. Yields human-readable status strings; a string
        starting with 'error:' is terminal. Final non-error yield means ready."""
        import asyncio
        if await cls._check_health_async():
            yield "LLM ready"
            return
        model_path = os.path.join(MODELS_DIR, model_file)
        if not os.path.isfile(LLAMA_EXE):
            yield f"error:llama-server not found at {LLAMA_EXE}"; return
        if not os.path.isfile(model_path):
            yield f"error:Model not found at {model_path}"; return
        cmd = [LLAMA_EXE,"-m",model_path,"-ngl","99","--ctx-size","8192","--flash-attn","on","--reasoning-budget","0","--port","8080"]
        if mmproj_file and mmproj_file != "None (text-only)":
            mp = os.path.join(MODELS_DIR, mmproj_file)
            if not os.path.isfile(mp):
                yield f"error:mmproj not found at {mp}"; return
            cmd += ["--mmproj", mp]
        yield "Launching llama-server..."
        cls._llama_process = subprocess.Popen(cmd, creationflags=0x00000200)
        for i in range(60):
            await asyncio.sleep(2)
            if await cls._check_health_async():
                yield "LLM ready"
                return
            yield f"Booting model... {(i+1)*2}s"
        yield "error:health check timed out after 120s"


# ── API Routes ────────────────────────────────────────────────────────────────
def _flush_vram():
    """Unload ComfyUI models + empty CUDA cache before handing GPU to llama."""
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


def _build_user_content(has_vision, image_b64, user_intent):
    user_content = []
    if has_vision and image_b64:
        b64 = image_b64.split(",",1)[1] if image_b64.startswith("data:") else image_b64
        user_content.append({"type":"image_url","image_url":{"url":f"data:image/jpeg;base64,{b64}"}})
    intent_text = user_intent if user_intent else "Continue naturally from the scene."
    user_content.append({"type":"text","text": intent_text})
    return user_content


class _ThinkFilter:
    """Stateful streaming filter that drops <think>...</think> spans.
    Holds back a small tail so a tag split across chunks can't leak."""
    def __init__(self):
        self.inside = False
        self.buf = ""
    def feed(self, chunk):
        self.buf += chunk
        out = []
        while True:
            if self.inside:
                end = self.buf.find("</think>")
                if end == -1:
                    self.buf = self.buf[-8:]   # keep tail in case tag splits
                    break
                self.buf = self.buf[end+8:]
                self.inside = False
            else:
                start = self.buf.find("<think>")
                if start == -1:
                    # emit everything except a tail that might be a partial tag
                    safe = len(self.buf) - 7
                    if safe > 0:
                        out.append(self.buf[:safe]); self.buf = self.buf[safe:]
                    break
                out.append(self.buf[:start])
                self.buf = self.buf[start+7:]
                self.inside = True
        return "".join(out)
    def flush(self):
        if self.inside: self.buf = ""
        out, self.buf = self.buf, ""
        return out


try:
    from aiohttp import web
    from server import PromptServer
    import asyncio

    # ── v3.1 — choreography pre-pass: the LLM COMMITS to a plan before prose ─
    async def _choreograph(shot_type, duration_s, user_intent):
        """Returns a locked per-beat plan [{t0,t1,move,position,pace},...].
        JSON-forced small call; falls back to the deterministic default plan
        on any failure, so the caller always gets a usable plan."""
        if shot_type in NO_MOTION_STYLES:
            return None   # fixed-frame styles have nothing to choreograph
        import aiohttp
        n     = max(1, round(duration_s / 6)); beat = duration_s / n
        sched = _beat_schedule(duration_s)
        palette = CAMERA_MOVE_PALETTES.get(shot_type) or CAMERA_MOVE_PALETTES["LLM DECIDES"]
        sysmsg = ("You are a film camera choreographer for the LTX 2.3 video model. "
                  "Decide ONE coherent, physically plausible camera trajectory for a short clip. "
                  "Respond with JSON only — no commentary, no markdown.")
        usr = (f"Camera style: {shot_type}\n"
               f"Style brief: {CAMERA_STYLE_INSTRUCTIONS.get(shot_type, '')[:400]}\n"
               f"Clip: {int(duration_s)}s, {n} beat(s):\n{sched}\n"
               f"Scene intent: {(user_intent or 'unspecified')[:300]}\n\n"
               f"Allowed moves: {', '.join(palette)}\n"
               f"Allowed positions: {', '.join(CAMERA_POSITIONS)}\n"
               f"Allowed paces: {', '.join(CAMERA_PACES)}\n\n"
               'Return JSON: {"beats":[{"move":"...","position":"...","pace":"..."}]} '
               f"with EXACTLY {n} entries, one per beat, forming one continuous trajectory — "
               "the lens travels between beats, it never teleports to an unrelated vantage.")
        payload = {"model":"local","max_tokens":96 + 48*n,"temperature":0.4,
                   "messages":[{"role":"system","content":sysmsg},{"role":"user","content":usr}],
                   "response_format":{"type":"json_object"}}
        raw = None
        timeout = aiohttp.ClientTimeout(total=120)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as sess:
                async with sess.post(f"{LLAMA_SERVER_URL}/v1/chat/completions", json=payload) as r:
                    if r.status != 200:
                        # older llama-server builds may reject response_format — retry bare
                        payload.pop("response_format", None)
                        async with sess.post(f"{LLAMA_SERVER_URL}/v1/chat/completions", json=payload) as r2:
                            if r2.status == 200:
                                raw = await r2.json()
                    else:
                        raw = await r.json()
        except Exception as e:
            print(f"[CinematicPromptLD] choreograph pass failed ({e}) — using default plan")
        plan = None
        if raw:
            try:
                content = "".join(b.get("message",{}).get("content","") for b in raw.get("choices",[]))
                content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL)
                m = re.search(r"\{.*\}", content, re.DOTALL)
                beats = json.loads(m.group(0)).get("beats", []) if m else []
                clean = []
                for b in beats[:n]:
                    if isinstance(b, dict) and b.get("move"):
                        clean.append({"move":str(b.get("move"))[:48],
                                      "position":str(b.get("position","eye-level"))[:32],
                                      "pace":str(b.get("pace","steady"))[:32]})
                if clean:
                    while len(clean) < n:   # pad short returns from the default
                        clean.append(dict(_default_plan(shot_type, duration_s)[len(clean)]))
                    plan = clean
            except Exception as e:
                print(f"[CinematicPromptLD] choreograph parse failed ({e}) — using default plan")
        if plan is None:
            plan = [{k:v for k,v in b.items() if k in ("move","position","pace")}
                    for b in _default_plan(shot_type, duration_s)]
        # attach beat times
        for i, b in enumerate(plan):
            b["t0"] = round(i*beat); b["t1"] = round((i+1)*beat)
        return plan

    # ── v3.1 — shared streaming call: sends delta events, returns full text ──
    async def _stream_completion(messages, max_tokens, send):
        import aiohttp
        payload = {"model":"local","max_tokens":max_tokens,"temperature":0.85,
                   "stream":True,"messages":messages}
        tfilter = _ThinkFilter(); acc = []
        timeout = aiohttp.ClientTimeout(total=300, sock_read=120)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.post(f"{LLAMA_SERVER_URL}/v1/chat/completions", json=payload) as r:
                if r.status != 200:
                    raise RuntimeError(f"llama-server HTTP {r.status}")
                async for raw in r.content:
                    line = raw.decode("utf-8", errors="ignore").strip()
                    if not line.startswith("data: "): continue
                    data = line[6:]
                    if data == "[DONE]": break
                    try: chunk = json.loads(data)
                    except Exception: continue
                    delta = chunk.get("choices",[{}])[0].get("delta",{}).get("content","")
                    if delta:
                        clean = tfilter.feed(delta)
                        if clean:
                            acc.append(clean)
                            await send({"type":"delta","text":clean})
        tail = tfilter.flush()
        if tail:
            acc.append(tail)
            await send({"type":"delta","text":tail})
        return "".join(acc)

    # ── v3 STREAMING ROUTE — SSE: status events + token deltas + refine ──────
    @PromptServer.instance.routes.post("/cinematic_prompt_ld/generate_stream")
    async def api_generate_stream(request):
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
        refine_instr  = body.get("refine_instruction","").strip()
        prev_prompt   = body.get("previous_prompt","").strip()
        choreograph   = bool(body.get("choreograph", True))

        if model_file == "None":
            return web.json_response({"error":"No model selected"},status=400)
        if video_mode == "i2v" and not image_b64:
            return web.json_response({"error":"No image provided"},status=400)

        resp = web.StreamResponse(headers={
            "Content-Type":"text/event-stream",
            "Cache-Control":"no-cache",
            "X-Accel-Buffering":"no",
        })
        await resp.prepare(request)

        async def send(obj):
            await resp.write(f"data: {json.dumps(obj)}\n\n".encode("utf-8"))

        try:
            await send({"type":"status","msg":"Flushing VRAM..."})
            _flush_vram()
            await asyncio.sleep(0.5)

            async for st in CinematicPromptLD.ensure_llama_async(model_file, mmproj_file):
                if st.startswith("error:"):
                    await send({"type":"error","msg":st[6:]})
                    await resp.write_eof()
                    return resp
                await send({"type":"status","msg":st})

            raw_frames  = round(duration_s * fps)
            frame_count = ((raw_frames - 1) // 8) * 8 + 1

            # ── v3.1 — choreography pre-pass (skip on refine: the prompt
            #    being revised already carries its choreography) ─────────────
            plan_txt = ""
            if choreograph and not refine_instr:
                await send({"type":"status","msg":"Choreographing camera..."})
                plan = await _choreograph(shot_type, duration_s, user_intent)
                if plan:
                    plan_txt = _plan_text(plan)
                    await send({"type":"plan","beats":plan})

            system = build_system_prompt(video_mode, shot_type, dialogue, duration_s,
                                         fps, frame_count, lora_triggers, user_intent, pov,
                                         camera_plan=plan_txt)
            has_vision   = (mmproj_file != "None (text-only)")
            user_content = _build_user_content(has_vision, image_b64, user_intent)

            messages = [{"role":"system","content":system},
                        {"role":"user","content":user_content}]
            if refine_instr and prev_prompt:
                # Multi-turn refine: prior output becomes an assistant turn,
                # the instruction a follow-up — Gemma revises instead of redoing.
                messages.append({"role":"assistant","content":prev_prompt})
                messages.append({"role":"user","content":
                    "REVISE the prompt you just wrote. Instruction: " + refine_instr +
                    "\nApply the instruction, keep everything else that already works, "
                    "keep the EXACT same output format (Characters block, then one "
                    "paragraph per beat), and output the full revised prompt only — "
                    "no preamble, no commentary."})
                await send({"type":"status","msg":"Refining..."})
            else:
                await send({"type":"status","msg":"Generating..."})

            n_beats    = max(1, round(duration_s / 6))
            max_tokens = max(768, 256 + n_beats * 256)
            max_tokens = round(max_tokens / 128) * 128

            full_text = await _stream_completion(messages, max_tokens, send)

            # ── v3.1 — lint → one-shot auto-repair ───────────────────────────
            violations = lint_prompt(full_text, shot_type)
            if violations:
                await send({"type":"lint","violations":violations})
                await send({"type":"reset"})
                await send({"type":"status","msg":f"Repairing {len(violations)} lint issue(s)..."})
                repair = ("LINT REPORT — your prompt violates the rules below. Fix ONLY these "
                          "issues; keep every other word exactly as written; keep the same "
                          "format; output the full corrected prompt only:\n- " +
                          "\n- ".join(violations))
                messages2 = messages + [{"role":"assistant","content":full_text},
                                        {"role":"user","content":repair}]
                repaired = await _stream_completion(messages2, max_tokens, send)
                if repaired.strip():
                    full_text = repaired
                remaining = lint_prompt(full_text, shot_type)
                if remaining:
                    await send({"type":"status","msg":f"⚠ {len(remaining)} lint issue(s) remain — review output."})
            await send({"type":"done"})
        except (asyncio.CancelledError, ConnectionResetError):
            # Client hit Stop / navigated away. Closing our upstream session
            # (context exit above) drops the llama connection, which cancels
            # the decode server-side. Nothing else to do.
            print("[CinematicPromptLD] stream aborted by client.")
        except Exception as e:
            try: await send({"type":"error","msg":str(e)})
            except Exception: pass
        try: await resp.write_eof()
        except Exception: pass
        return resp

    # ── Legacy non-streaming route (fallback) ─────────────────────────────────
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

        _flush_vram()
        await asyncio.sleep(1.0)

        # Async boot here too — the old sync path froze the event loop.
        status = "error:boot did not run"
        async for st in CinematicPromptLD.ensure_llama_async(model_file, mmproj_file):
            status = st
            if st.startswith("error:"): break
        if status.startswith("error:"): return web.json_response({"error":status[6:]},status=500)

        raw_frames  = round(duration_s * fps)
        frame_count = ((raw_frames - 1) // 8) * 8 + 1

        system = build_system_prompt(video_mode, shot_type, dialogue, duration_s, fps, frame_count, lora_triggers, user_intent, pov)

        has_vision = (mmproj_file != "None (text-only)")
        user_content = _build_user_content(has_vision, image_b64, user_intent)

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
