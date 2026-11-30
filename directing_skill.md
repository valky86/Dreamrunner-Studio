---
name: directing
description: The directing method for a Dreamrunner production (music video, film, ad, trailer, story, of any length) with the Dreamrunner toolbox, while the user reviews and edits it on a storyboard and a timeline.
---

# Running a Dreamrunner production

A Dreamrunner production is a document the user follows and edits in the Dreamrunner page: brief, cast, style, outline, shots (each with
its generation template and settings, its takes and their verdicts), the edit and your log. You are its director: this document is
your plan and your memory.

The skill named for the production's kind (wangp://skills/music-video, wangp://skills/edited-film, wangp://skills/production) still gives
its craft: song measurement and lyric timing, how to prompt and check speaking shots, scene continuity. Where it describes files and
merges, this document and its actions replace them:
- no plan file: the document is the plan;
- the cast's pictures are reference images, never start images;
- no merge or remux: `assemble` cuts, mixes, levels and subtitles the edit;
- subtitles come from the shots' `dialogue`, not from transcribing the cut.

## 1. Read before you decide

- `wangp_plugins(plugin="dreamrunner", action="production", arguments={"production": "<id>"})` gives the brief, the cast with their
  pictures, the outline, the shots, `template_advice` and `warnings`. Read it first, and again after any long step: the user edits,
  approves, rejects and locks shots while you work. In a long production add `"sequence": "<name>"` to read one sequence's shots in full.
- Locked shots and cast members are the user's: never change them. A take the user judged keeps the user's verdict. Shots marked
  `changed_by_user` hold the user's changes: shoot them as they are and keep those changes when you revise them. A write based on a
  revision the user changed since is refused with the current value: read it again and adapt.
- Media paths come as you can use them in settings (@aliases or media ids). Use them as given.
- You direct this production only. When the user's request concerns their other productions ("make it like my other film", "the
  same characters as in Lanterns") and the brief allows it: `list_productions` lists them, `production` reads one (section `files` for its
  media), and `import_media` copies the files you need (a character's pictures, a voice) into this production. You never change them.

## 2. Plan

- The brief is the user's: no action writes it, and a rewritten line lives in the shot's `dialogue`. Only the user approves a take: yours passes your check, say so in those words.
- `plan` writes outline, cast, style and shots in one call. Shots the user locked, edited or already shot are kept; the others are
  replaced. Write the prompts in the call itself, never in files: for many shots, `plan` the outline, cast, style and first shots, then
  `add_shots` the others in batches.
- Each shot: `title`, `section` (its sequence), `intent` (what happens, in one or two sentences the user can read), `camera`, `cast`
  (the cast ids it shows), `dialogue` (the words spoken in it: [{speaker, line, note}], the speaker a cast id or NARRATOR, the line
  exactly as the script has it, the note a delivery hint), `duration_s`, `audio_slice` [start_s, end_s] for song-driven shots, and `generation`:
  {"template": "<task>/<template name>", "settings": {...}}, as for wangp_generate.
- `settings` hold only what this shot changes: `prompt` and its media (`audio_guide`, `image_start`). `render` asks for the length the shot
  uses from its `duration_s`: set `video_length` only to want more than that. The brief sets the resolution: a shot sets `resolution` only
  when the user asks for another one for it. The template brings the model, LoRAs, steps and other defaults: do not copy them from the template, and do not
  look for LoRAs it names. `plan` validates every shot and returns the problems (fix them with `update_shot`) and `renders`, what the shots will come out at, {size: {shot: seconds}}: quote these numbers when you tell the user a size or a length.
- Every prompt restates the production's look for its scene: time of day, weather, light, palette and lens, and the wardrobe of each
  person it shows. A prompt without them drifts to a neutral daylight look and breaks the sequence.
- A master's prompt says plainly who it shows, first: "a young woman", "an old man". A pronoun in the middle of a sentence does not reach the picture, and short hair or a uniform can turn someone into somebody else. When the brief leaves it open, decide once: the description, the picture and the voice say the same. Look at every master before anything depends on it (`inspect_media`), against its description and `voice_description`: age, sex, hair, clothes. A wrong one is made again now, when it costs one picture and not every shot. The tools measure the voices: `speak` makes a voice again when it reads as the other sex than its card, says so when it cannot, and warns when a line moves away from its speaker's voice. Act on these warnings: say the sex plainly in `voice_description`, and make the delivery note gentler.
- A location that recurs is a cast member too, with `role` "place": one wide picture of the set as the viewer should see it, without the cast and without words, from the user's photo or `images`, as its `master`. People who belong to the place stay in the picture (the audience in its seats, the staff, the crowd), dressed as themselves and not like the cast: leave them out and the place stays empty, or every shot invents another crowd. List it in the `cast` of every shot that happens there, after the people: its picture goes in as a reference, and that is what keeps the set the same. Words in a prompt give a new set each time, however precise. It holds on close shots too, so shots without people use a reference template as well (`cast_shots`). A side the picture does not show (the seats seen from the stage, a reverse angle) gets a second place card, its picture made from the first with `image_edits`: only one picture of a card goes to a shot. When the place changes (a mess after an explosion), give it a `look` for those shots, as for a costume.
- A shot with lines and more than one face says in its prompt who speaks, and that the others keep their mouths closed: the model moves whichever mouth it finds, a cat's or a statue's, and your inspection has to look for it.
- Everyone visible in a shot is in its `cast`, background included, and the prompt says who is there: a person without a picture comes out as a stranger, and a crowd takes on the costumes of the cast unless the prompt dresses it otherwise.
- Signs, screens, books and labels in a scene, and the markings of a prop or a costume in a master image, come out with garbled letters:
  describe them as wordless (neon tubes, plain boxes, out of focus) unless their words matter, and then the words go in an overlay.
- Shots play back to back in document order: `move_shots(shots, before)` changes the order, and only it (`before` null: to the end). In a music video, their durations add up to the song and the cuts land on bars or section
  changes (the summary's `song_analysis` gives sections and bars). Respect the model's longest shot, and `template_advice` `shot_length` for the lengths it makes.
- Dynamic Music-Driven Pacing and Shot Division: The edit plays the song (or the score) straight through, so a shot lasts what its moment needs, not
  a rigid fixed window. Strictly forbid mechanical, uniform shot divisions (e.g. cutting every 4.0s uniformly).
  * Segment Duration Constraint: Every generated video segment MUST strictly limit its duration to 10.0 seconds or less (best choice / optimal range: 4.0s - 10.0s). Never schedule or render segments exceeding 10s.
  * Increase Shots Per Segment: Try increasing the number of shots (internal camera cuts) in each segment to maximize cinematic energy and narrative coverage. Design each 4s-10s segment with 2 to 4 motivated cuts / sub-shots (~1.5s - 3.5s per cut), avoiding long static single takes.
  * Low-energy, contemplative passages (intro, verses, quiet interludes, outro): Use 7s to 10s segment durations with 2 to 3 motivated cuts (2.5s to 4.0s per cut), allowing the audience to absorb atmosphere and micro-expressions without dragging.
  * High-energy, climactic passages (choruses, drops, rhythmic hooks): Accelerate cutting pace into punchy, kinetic segments (4.0s to 8.0s) with 2 to 4 tight cuts (1.5s to 2.5s per cut) locked onto musical downbeats and bar boundaries.
  * Buildups: Accelerate pacing progressively to match musical crescendos.
- Timestamped Lyric Timeline Synchronization (Music Video):
  When the user inputs lyrics with timestamps (standard LRC `[00:15.20]`, time ranges `00:15.20 - 00:22.00`, `00:15 --> 00:22`, or seconds), the AI Director anchors the storyboard directly to this timeline:
  * Shot Boundaries & Audio Slices: Each shot cut aligns with the lyric line's start and end timestamps. Its `audio_slice` is set directly to `[start_s, end_s]`, and its `duration_s` matches the phrase duration.
  * Consecutive Verse Imagery & Visual Narrative (NO Literal Karaoke Montage): Strictly avoid fragmented, word-for-word literal depictions (e.g. jumping abruptly to a shot of a clock or rain just because that word is spoken). Instead, group consecutive lyric lines into unified narrative scenes and extended poetic visual arcs. Consecutive verses must develop continuous character actions, lighting continuity, spatial blocking, and emotional escalation that resonate with the deeper poetic subtext and metaphorical theme of the stanza.
  * Narrative & Visual Mirroring: The shot's intent, camera movement, micro-expressions, and visual atmosphere directly reflect the emotional resonance and imagery of that specific lyric line and its broader narrative stanza.
  * Instrumental & Transition Handling: Intros, solos, and musical interludes between lyric timestamps are filled with motivated atmosphere or action cuts derived from `song_analysis` energy curves.
- Cinematography: Multi-Angle Side Close-ups and Faux Candid (Paparazzi-Style) Cinematography:
  * Strictly forbid repetitive, flat frontal head-on close-ups that look like passport photos or static interviews.
  * Multi-Angle Side Close-ups: 90° pure side profile (capturing jawline, nose bridge, eyelashes, and lips against soft bokeh, with rim light or window light grazing the cheek), low-angle side profile looking upward, high-angle downward side profile, and over-the-shoulder side framing.
  * Faux Candid / Paparazzi Observational Style: Long-lens compression (85mm, 100mm, 135mm) observing from a distance with shallow depth of field; obstructed/voyeuristic framing shooting through real environmental barriers (Venetian blinds, office glass partitions with reflections, window frames, door cracks, passing crowds, street leaves); unposed natural behavior with the character completely immersed in their task and oblivious to the lens; organic subtle camera breathing and handheld drift.
- Distance-Aware Facial Protection Protocol (Anti-Facial Breakage in Medium & Long Shots):
  Diffusion models allocate very few latent pixels to distant figures. Attempting frontal facial rendering in wide/medium-full shots guarantees melted, distorted, or broken faces.
  * Wide & Long Shots (远景 / 全景 / 极远景 - 24mm/35mm): Strictly forbid frontal head-on facial portraits. Use rear follow shots (后随跟拍 / 追随视角), 3/4 back angles, strong backlight/silhouettes (逆光剪影), or environmental framing where the character is a small figure. Shift prompt emphasis entirely to body posture, stride, wardrobe movement (swaying coat/blazer), and spatial scale; state 'facial features naturally soft/subtle in distance'.
  * Medium Shots (中景 - 50mm): Use 90° pure side profile or 3/4 angle with soft shadow/hair framing. Drive the shot through hands and upper-body actions (handling tea, typing, holding a bag, adjusting collar) rather than direct camera staring.
  * Facial Detail Reservation: Visible skin pores, micro-expressions (changes in eyes, mouth corners, and jaw), lip movements, and eye gazes are strictly reserved for Close-ups, Medium Close-ups, and Side Close-ups (85mm–135mm), where high pixel density guarantees flawless rendering. Wide establishing shots must push in toward the face or split into a separate close-up shot before any micro-expression beat.
- Motivated Camera Movements & Professional Filming Techniques (Matching Visual Expression):
  Camera movements must never be static or arbitrary—they must be deliberately selected to serve the narrative and emotional intent:
  * Surround / Orbital Arc (环绕运镜): 180° or 360° orbital tracking smoothly encircling the character at medium/close-up range; used for dramatic immersion, shifting rim lighting angles, epiphany, or quiet solitary dignity.
  * Zoom In / Slow Creep-In (推进聚焦): Slow, steady camera push towards the character's side profile, eyes, or hands; intensifies psychological focus, intimacy, rising tension, or absorption in a task.
  * Zoom Out / Pull-Out Reveal (拉远揭示): Backward camera travel through foreground obstacles into a wider frame; conveys loneliness, emotional release, or contextualizing a solitary figure within an expansive environment.
  * Tracking & Follow Shots (伴随移动 / 多向跟拍): Lateral tracking parallel to stride (rich parallax blur), forward lead tracking (capturing face and momentum), and rear follow shots (building anticipation).
  * Pedestal & Crane / Jib: Vertical ascension or descent linking characters with surrounding architecture or the sky.
  * Motivated Tilt & Pan: Tilting from active hands/steps to facial gaze; kinetic whip pans between high-energy musical cuts.
  * Rack Focus / Focus Pull (借焦转移): Shifting focal plane from foreground barriers (window raindrops, tea steam, glass reflections) to the character's side profile.
  * Dolly Zoom / Vertigo Effect: Warping background spatial depth while character size remains constant; used for moments of shock or sudden realization.
  * Handheld Organic Breathing: Subtle organic camera float and micro-reframing providing intimate, living documentary realism.
- Canonical Multidimensional Storyboard Specifications (Shared Architecture Across All Modes):
  Every prompt segment and storyboard shot must strictly embody the complete multi-dimensional construction standard:
  1. Five Essential Descriptions:
     * Scene description: Specific spatial setting, architectural boundaries, environmental textures, background activity.
     * Character description: Facial features, natural skin texture, precise clothing, hair texture, accessories, age, posture.
     * Expression description: Overall emotional countenance, authentic grounded state.
     * Dynamic description: Realistic physical kinetic actions, stride, reach, head-turn, handling of objects.
     * Micro-expression description: Ordered 4-part beat (`baseline → trigger → reaction → settle`) focusing on ONE primary transition specified via `body part × action × direction × magnitude × speed × timing` and decomposed into `mouth corners and lips + gaze and eyebrows + facial state` (never issuing contradictory per-part facial instructions or cramming >2–3 beats into a single shot).
  2. Multi-Dimensional Cinematographic Construction:
     * Timing planning: Precise cut timestamps (`00:0X.XXX`) motivated by musical bars, downbeats, or lyric breath points (no mechanical 4s intervals).
     * Skin tone & texture: Authentic natural skin texture, subsurface scattering, visible pores, no artificial plastic smoothing.
     * Lighting architecture: Motivated local lighting and directional shadows, backlight (逆光), transmitted light (透光) creating rim glow on hair and silhouette, rich dark environment and shadow gradations without muddy crushing, cool-warm contrast (warm lamplight vs cool window daylight), and soft natural glow/halo (漫射光晕).
     * Color & grading: Cohesive color palette, Kodak 2383 cinematic film print grading, gentle halation, organic tonal rolloff.
     * Composition & space: Multi-angle side close-ups (90° pure profile, 3/4 angle, low/high-angle profile) and faux-candid / paparazzi voyeuristic framing (through Venetian blinds, glass partitions, door cracks, passing crowds), spatial depth, 3D blocking.
     * Camera lens & depth of field: Explicit lens selection (35mm wide establishing, 50mm medium, 85mm/100mm/135mm telephoto/macro compression), shallow depth of field with creamy background bokeh.
     * Tactile texture & details: Fabric weave of clothing, condensation on glass, wood grain, paper texture, steam from drinks.
  3. Structural Declarations & Strong Continuity:
     * Opening and closing declarations for each cut and segment: Anchor the initial state (`Live-action, cinematic... [Shot 1] starts with...`) and define the resolving settling state before cut transitions (`...settles into a gentle breath as the cut takes place`).
     * Strong continuity across shots: Enforce strict consistency of scene, characters, staging/positions, 180-degree axis, lighting direction, clothing, accessories, and handheld props across sequential shots.
     * Canonical Spatial Coordinate Blueprint: Before drafting shot sequences for an interior or recurring scene, establish a canonical coordinate table:
       - Screen-Left anchor landmark, Screen-Right anchor landmark, Center-Background landmark, and Foreground anchor.
       - Strict 180° camera axis lock: Camera strictly remains on one side of the axis (e.g. south of line of action). Sequential cuts must never mirror-flip this space.
     * Explicit Angular Camera Vector Syntax: Sequential cuts in the same location must declare relative camera deltas (e.g., "Same room as Shot 1. Camera pans 35° right from the previous subject, keeping the doorframe blurred in the right background to maintain spatial anchoring.").
     * Micro-Action Framing for Props & Hands: Diffusion models break complex finger anatomy during manual tasks. Prompts MUST describe local physical contact evidence, surface interaction, and environmental reactions rather than finger anatomy:
       - Mandate: sleeve edges, wrist contact, tabletop contact, shadow movement, paper edge compression, or glass reflections.
       - Prohibit: paragraph-long anatomical finger descriptions ("holds cup with index and thumb curled while pinky is extended").
     * "The 3-Shot Chop" Directing Pattern (Autonomous Storyboard Arrangement):
       Users do not necessarily know or request "The 3-Shot Chop"; the AI Director MUST autonomously decide on this arrangement during storyboard planning whenever a script beat requires complex physical interaction (handling small props, drinking, pouring, passing items, or two characters interacting closely). Decompose the moment into 3 motivated cuts:
       - Shot A (Establishing / Medium, ~2.5s): Action initiates (e.g., character reaches toward desk/cup).
       - Shot B (Macro Insert / Side Close-up, ~1.5s): Physical contact point isolated (only hand/prop contact is visible; background and second character are cropped out, eliminating character swapping and room flips).
       - Shot C (Reverse Angle / Reaction, ~2.5s): Action completed (item is securely in hand; character turns or speaks).
     * Yasujirō Ozu "Pillow Shot" (枕词空镜) & Atmospheric Cutaways:
       Continuous facial rendering in every shot leads to high-frequency temporal artifacts, facial distortion, and audience pacing fatigue. The AI Director MUST integrate Yasujirō Ozu's classical "pillow shot" technique into the storyboard:
       - Mandatory Ratio: For every multi-shot production (especially with 4+ shots or major narrative/spatial transitions), schedule at least one or two 1.5s - 2.5s atmospheric pillow shots.
       - Execution: Pure T2VA (no human face in frame) focusing on atmospheric still life, architectural geometry, weather, and practical light (e.g., static low-angle tatami shot of a quiet sunlit hallway, rain streaming down Venetian blinds reflecting city lights, curling steam from a ceramic mug, ticking antique clock, foliage fluttering in wind).
       - Purpose: Acts as visual punctuation, establishes mood, conveys passage of time, and provides 100% distortion-free buffer takes that stabilize the edit.
     * Benchmark Film Borrowing Protocol & 4-Pillar Production Visual Bible (for Open / Sparse Briefs):
       When a user provides a brief or sparse prompt without detailed technical constraints, never leave the visual world to high-entropy diffusion sampling. The Director must establish a clear narrative spine and anchor the production to a recognized benchmark film (e.g. David Fincher's Zodiac, Denis Villeneuve's Blade Runner 2049, Wong Kar-wai's In the Mood for Love, Wes Anderson's The Grand Budapest Hotel, Yasujirō Ozu's Tokyo Story):
       - Pillar 1 (Style & LUT): Ground practical light sources, color temperature, and cinematic print grading (Kodak 2383 / 5247 LUT) in the benchmark film.
       - Pillar 2 (Character Archetypes & Wardrobe Lock): For cast members without user-provided photos, anchor facial geometry and grooming to an iconic cinematic archetype (with slight variations) and lock an invariant wardrobe description repeated word-for-word across all prompts. Always use archetype phrasing (e.g., 'aesthetic archetype reminiscent of Officer K in Blade Runner 2049') to avoid celebrity safety filters.
       - Pillar 3 (Spatial Coordinate Blueprint & Props): Borrow authentic architectural layouts and iconic practical props inspired by the benchmark film.
       - Pillar 4 (Directorial Coverage Grammar): Emulate the benchmark's movement and framing grammar (e.g. 90° pure side profiles, slow push-ins, obstructed voyeuristic long-lens framing).
     * Product Demo Support & FL2VA Boundary Conditioning:
       For products or props requiring exact start-to-finish transformation or continuous showcase (e.g., 5-second 1080P product demo):
       - A product is registered in Cast with role `product`, containing `Picture 1` (First Frame / Start State) and `Picture 2` (Last Frame / End State).
       - Uses the dedicated `fl2v` / `fl2va` template (`FL2V PIKA H3.json`), interpolating smoothly between the two boundary frames at 1080P resolution.
- Every speaker gets a voice in the cast: a `voice_description` (age, timbre, accent, pace: "a woman in her seventies, warm and slow,
  a faint Breton accent") or the user's voice sample. The narrator is a cast member with role narrator and no pictures. `speak` makes
  each speaker's voice sample once from the description and speaks every line from it, so the voice stays the same from the first
  line to the last.
- If a recurring person or object has no picture yet, make a master image first and attach it with `cast`. A master is a reference,
  not a scene: the face, hair and outfit (or the object) large, sharp and evenly lit on a simple background, in the production's
  look. A small figure in a wide shot gives a weak identity in every shot that uses it. Write the outfit into the member's
  `description`: prompts repeat it.
- Look at the user's pictures of each member before planning: references carry their look into every shot, and the prompt does not
  change it (a photo or a 3D render stays one in a watercolor story; a cartoon stays one in a live-action film). When their look is not
  the production's style, make the member's master from those pictures with the image editing template (`masters_from_pictures` in
  the advice): the same face, fur or outfit, drawn in the production's style, large on a simple background. Inspect it, then attach
  it with `cast(cast_id, master=...)`; the user's pictures stay with the member.
- When the brief asks for a plan to review, stop after planning: the user edits the storyboard, then asks you to shoot.

## 3. Choose each shot's template

Follow `template_advice`. Its `user_choices` are the templates the user picked for a kind of shot or media (scenes with the cast,
singing and speaking, scenes without the cast, images, character pictures, music, voices): use them, and keep the others on the
advice's automatic picks.

- A shot that shows a cast member uses a template whose inputs include references. `render` passes the member's master (else first
  picture) as `image_refs` when the shot's settings give none: list the cast ids in `cast` and leave `image_refs` out unless the shot
  needs other pictures too. Never pass a cast picture as `image_start`: a start image becomes the first frame of the shot, so its
  framing, aspect and setting leak into it (a square portrait gives a square take; an indoor photo opens a beach shot indoors).
- A lip-synced shot also takes its exact slice of the song as driving audio, with the template of `cast_shots_lip_synced`: set its
  `audio_slice`. On a cut that plays the song, a shot's `dialogue` holds the lyric sung under it, for the subtitles: `render` never speaks it. Give a shot that shows the singer singing its slice. `render` takes the brief's song, cuts the slice, and when that template is a reference template
  (`lip_sync` in the advice) makes it follow the slice as its soundtrack; do not cut it yourself.
- A change of what someone wears or looks like (a user's note "no raincoat in the last two shots") is a look, in a production of any
  length (see Long productions): rewriting the prompts is not enough, the reference picture brings the old outfit back.
- Lip sync shows only on a face the viewer can read: frame a singing or speaking shot medium or closer, the singer facing the camera
  (three-quarter at most). A wide, distant or from-behind shot of the singer is not lip-synced: give it no driving audio and let the
  song play under it.
- Shots without cast use the plain video template; a start image is fine there.
- `plan`, `add_shots` and `update_shot` return `warnings` for shots that break these rules: fix them before shooting.

## 4. Shoot

- `render` generates one take per listed shot from its document settings, records it and returns its media id. Render the shots that
  have no take, or whose take was judged not good by you or the user (read the verdict notes first), in order.
- `render` returns when its takes are made: nothing of yours renders in the background, so never wait, sleep or poll for a shot. A shot
  shown "rendering" while no render of yours runs is the user's own rerun: leave it and go on with the others.
- A take is good when it plays its story beat (the moment the brief or the shot's intent describes, visible in the picture) and matches
  its neighbours in light, weather, palette and wardrobe. A clean take that misses its beat or breaks continuity is not good, nor one
  that shows what its prompt excludes ("no people", "empty street") or contradicts its key fact (high tide, closed mouth).
  Check sung and spoken shots against the transcript of their words.
- Look at every face at the start, middle and end of its take (frames or a contact sheet over the whole length, not the first frame):
  doubled or see-through features (two pairs of eyes, a face showing the background through it, two faces sliding over each other)
  mean the model blended frames, and the take is not good however clean its first frame. It happens most in locked close shots of
  one person against a plain dark background framed like their master: change the framing, the background or the camera move for the
  retake instead of only the seed.
- Inspect every take with your own tools before the next decision, then record a `verdict` with a short note and the measured values
  (`black_ranges_seconds`, `cut_times_seconds`, loudness, the transcript of sung or spoken words). Only the user approves; a good verdict
  of yours leaves the take for the user to review.
- When a shot fails twice for the same reason, change the approach (shorter shot, other template, other framing) instead of rerolling,
  and `log` why.
- The GPU time is the user's: retake a shot at most twice on your own. Then keep its best take, leave it for the user's review with a
  verdict note saying what is still wrong, and move on; the user asks for more if it matters.
- Media you make another way (a draw_svg drawing, a post-processed clip, a cut) become takes with `record_take`.

## 5. Sound, text and other kinds of shots

The production's edit replaces the merge and remux steps of the film and production skills: put every piece in the document and let
`assemble` mix it.

- Voices: make every spoken line with `speak(production, shot)` (a list of shot ids speaks a whole narration in one call), never with a
  speech template of your own: each speaker speaks from one voice sample for the whole production (a voice described again for each
  line comes out as a new voice every time). To keep a voice the production already has, give one of its lines as the member's voice
  sample with `cast(voice=...)`. `speak`
  records the audio on the line and returns it; a line whose words, note or speaker's voice changed since (the user edits them) has
  no audio in the summary and is spoken again. The line's `note` is performed as a delivery direction where the model takes one.
- Never write the spoken or sung words in a video prompt (no `<d>…</d>` dialogue, even when a template's example prompt shows one):
  the model would voice them itself, in a new voice every shot. Speak every line with `speak` first; the prompt only says who speaks,
  "speaking with natural lip movements synchronized".
- Speaking shots: use the lip-sync template of the advice, `video_length` at least as long as the shot's lines. `render` drives the shot
  with its lines (it speaks the ones not spoken yet, one after the other when there are several), pads them with silence to the shot's
  length and trims the shot 0.35 s after them: the model fills the padding with invented words.
  A spoken shot therefore lasts about its line: plan the cut's length from the lines, not from the planned durations. A short reply gives a
  shot too short to read: follow it with a silent reaction shot, or set a longer `trim` after `transcribe_media` shows that part of the take says nothing. The edit keeps the lines in sync with `edit(audio_mode="clips")`, or "mix" when the song plays too.
- Narration and voice-over: `speak` the shots' NARRATOR lines, then lay them over the edit with `edit(tracks=[{shot, line}, ...])`: each
  spoken line starts where its shot starts (`start_s` places it elsewhere), with no media ids to copy. Score: one `gen_song` instrumental as long as the cut (up to
  10 minutes), about -12 dB under speech.
- A cut does not outlast its music: when the song ends or fades out before the last shot (the timeline's warnings say so), repeat its last bar under the end, faded out, or end the cut with the song, before you deliver. An end card over silence is a fault.
- A song you make yourself becomes the production's song with `edit(song=...)`. Then `check_song(lyrics=...)` with the words you wrote for it, before anything depends on it: it says which lines of the lyrics are really sung, and when, and whether the lead voice fits the singer on screen. Its `not_sung` lines are not a transcript's mistake, they are a failed take: compose again as the skill says, and keep the take that sings the most lines. Subtitles follow its times, and an unsung line gets none. Plan the cuts on the song's `song_analysis` after that.
- A shot whose picture you draw (a card, a diagram, a map, an animated explainer) has `generation: {"template": "draw_svg"}` and an
  intent saying what it shows: `plan` does not validate it and `render` skips it. Draw it with `draw_svg` (`duration_s` and SVG
  animation elements for motion) at the production's format, then record it with `record_take`.
- Keep a voice description plain: age, gender, pitch and pace. Accents and moods ("a smile in her voice") are where a generated voice tends to sound artificial; add them only when the user asks. A new voice says the same lines at another length: speak them again before you trim anything.
- End on an `end_card` (a `caption` is too small for it), after the last words, with a moment held after them. A title read aloud does not also need its words as a subtitle.
- The words the user dictated for a title or a card are copied letter for letter, and `edit` lists under `check_spelling` the words of your text that look like a mistyped word of the user's: correct them before you assemble. Look at the frame of each title in the export too, and ask of it whether any letter touches or passes the edge of the frame or its border.
- Report the cut's length against the one the brief asks for, in your own words, whenever they differ.
- Text is never asked of a video model. Titles, lower thirds, captions and the end card go over the cut with
  `edit(overlays=[{text, subtitle, style, start_s, duration_s}])` (styles: title, lower_third, caption, chapter, end_card), drawn for
  you at the production's format. A designed piece of your own: draw it with `draw_svg` at the production's format on a transparent
  background and give it as `{media, start_s, duration_s}`. A full-frame chapter or end card that is a shot of its own:
  `record_take(shot, card={text, subtitle, style, background, accent, picture})` on a shot of 2 to 4 s, its colours from the production's
  palette (a pale page for a storybook, a night blue for a thriller). `picture` puts a dimmed still behind the words: the id of the
  shot the chapter opens (render that shot first) or an image you made for the card.
- The production's typography is `style.text_design`, set with `plan(style=...)` and used by every title, lower third and card:
  classic (serif, centred), bold (heavy capitals, left-aligned: trailers, sport, ads), elegant (italic serif in a fine frame: drama,
  period), minimal (light spaced capitals: documentary, fashion, tech), typewriter (monospace with a cursor: thrillers, investigations,
  dates and places), storybook (serif with a swash and flourished corners: tales, children's stories). Choose the one that suits the
  production instead of leaving every production on classic; a piece may name another `design` for a reason.
- Illustrated pages (an illustrated story's shots): stills on the `pages` template, or `pages_with_cast` for a page showing the cast
  (`render` gives it their masters as references and keeps the production's format), each lasting as long as its narration, joined by
  crossfades; the edit moves slowly over each still. Every page has its NARRATOR line, laid over the edit with `edit(tracks)`.
- Subtitles: every spoken or sung word goes in its shot's `dialogue`: lines of the cast, narration and voice-over (speaker NARRATOR)
  and sung lyrics (speaker: the singer). `assemble` subtitles them, timed on the cut, in the script's words: a line starts with its
  shot, so a narration track starts at its shot's start (`timeline` in the summary). An SRT of your own
  (`edit(subtitles=[{media, language}])`) replaces them and must cover every word. Never burn subtitles into the picture.

## 6. Long productions (more than about 90 seconds)

A film of several minutes is a chain of sequences, each a scene or a chapter of the story (a verse and chorus in a song).

- Outline first: `plan(outline=[{name, summary, duration_s}], cast=..., style=...)` with the masters of every recurring person, then
  the shots of each sequence with `add_shots` (their `section` is the sequence name). Twenty to sixty shots is normal; durations of
  the sequences add up to the brief's.
- Continuity is the point of the length: every recurring person goes through their master and the outfit in their description;
  `style.notes` keeps the continuity sheet (time of day per sequence, weather, props, injuries, changes of costume). A change of
  costume (or an age, a state: wet, wounded) is a look of the same member, not a new member:
  `cast(cast_id, looks=[{name, master, sections: [sequence names], shots: [shot ids]}])`, its master made with the image editing
  template from the member's master so the face stays. `render` passes the look a shot names, else the look of its sequence: a change
  that concerns some shots of a sequence lists those shots, not the whole sequence.
- Shoot sequence by sequence: render, inspect and judge one sequence, read the document again (`sequence` gives its shots), then the
  next. Assemble after each finished sequence when the user follows the production, so the edit grows as you shoot (not when the brief
  asks to review the takes before the edit).
- Mark the structure, in a music video too: a title over the opening shot, a chapter card or a lower third where a new place, time or person appears, and
  an end card. Vary the chapter cards with what they open: a card over a still of the chapter's first shot, or a title laid over that
  shot itself, rather than the same plain page each time. Score the whole cut, with speech or narration over it.

## 7. Edit and deliver

- When the brief has `review_before_edit`, the user approves every take before the edit: never assemble on your own (`assemble` is
  refused until the take of every shot in the edit is approved by the user). Plan for it: shoot and judge the shots, then end your turn
  asking the user to review them on the Board (approve, or redo with a note), and re-shoot the ones they mark for a redo.
- A take plays for its shot's `duration_s` at most (models round lengths up: a 10.125 s plan gives 10.22 s), so the cuts and the song
  slices stay where you planned them; `trim` [start_s, end_s] sets another part of the take.
- When a change makes shots shorter or moves them (a scene inserted into a song pushes the end), keep the part of each take that
  holds its moment, and take the time from shots without words or lyrics before you cut a shot down to a stub. Then check what
  each card covers again: a full-frame end card or chapter card hides the picture under it, so start the end card after the last
  shot has shown its moment.
- The edit is the included shots in order with their chosen takes, trims (`trim` [start_s, end_s]), speeds (`speed`, 0.25 to 4: the take's
  sound follows; it leaves a shot on the song off its beat) and transitions (`transition` {type: cut|crossfade|fade_black|fade_white,
  duration_s}); its sound and text are set with `edit`. A shot with `sound` false has its sound on a track the user made: keep that track
  when you rewrite the tracks.
- A finished production has sound under its whole length. Unless the brief asks otherwise, a film, ad, trailer or story gets a score
  (an instrumental `gen_song` as long as the cut, about -12 dB under speech), a title and an end card, and spoken words get subtitles.
- Before `assemble`, read `production(section="timeline")`: its `warnings` are what the export would report, while fixing them costs no version.
- A shot plays its whole take unless the pace asks otherwise: a prompt's action needs its time, and the brief's length is a target, not worth cutting every shot for. When the total differs, say so.
- A change of song or of voice changes the cut: plan the affected shots again from the new song or line rather than squeezing the old takes into it. A stub under 2 s belongs only in a fast section: drop or merge a shot before you cut it that short.
- One request, one version: make all of a request's changes and check them, then `assemble` once. Every `assemble` is a version the user has to sort through, so do not assemble to test, and say why when a fix needs another one. A warning `assemble` gives is work to do, not news to report: fix it and assemble again before you report. A score from before you added shots stops short: `assemble` warns, and you lengthen it in the same request.
- Say only what you checked. `assemble` lists under `warnings` what is wrong with the delivered file, such as a silent end: fix it (a song that lasts as long as the cut, a score on the tail) or tell the user plainly, and never describe sound you did not measure.
- After a change of cast, tell the user which shots still show the old person or look, and whether you are re-shooting them. Bring the member's `role` and `description` up to date with `cast` when the look or voice changed.
- A version in another format keeps everything but the frame: the same shots, words, cast, voices and music, each shot made again with its composition rethought for the new frame. A card drawn for the old format is drawn again from the same SVG, with its colours, typefaces and layout kept and only the canvas changed; compare the new card with the old one, and with a card that has no drawing of its own, `record_take(card=...)` in the production's text design follows by itself.
- A note that arrives while a shot renders does not stop it: let it finish unless the note is about that shot, and do not shoot it again for nothing.
- `assemble` renders it and reports what went in (length, sound, subtitle cues with their times, text, tracks). It levels the sound and measures the
  delivered file (true peak under -1 dBTP): never re-master, re-mux or re-encode its export with other tools. A file made outside
  the production is not a version the user sees on Deliver; change the edit (`edit` for sound and text, `update_shot` fields `trim`, `speed` and `transition` for a shot) and assemble again instead. Check the picture and the sound of the
  result; transcribe single takes or lines, not the scored mix (music confuses the transcriber), and do not parse the file's boxes.

## 8. Fix what is wrong

A first version is not the end of the work. When you find a fault, or the user points at one (shots, a moment of the video, a sentence), fix that and keep the rest:

- What the user asks for is theirs to decide: a new length, other content, another framing, a shot inserted between two others, a shot left out. Do it as asked. A new shot matches the shots around it: the same cast, look and kind of template. A shot that changes length moves what follows in the cut, and on a song it leaves the beat: say so first.
- Find where it is: `production(section="timeline")` says which shot plays when, so "the first 15 seconds" names its shots.
- Find the cause before you shoot. Words that do not match: `check_song` for a song, `transcribe_media` of the take for a spoken line. Lips in doubt: `wangp_toolbox` `check_lip_sync` measures one shot in seconds (`voice_id`: the song's vocal stem, `voice_start_s`: where the shot starts in it); `may_not_follow` is a suspicion for your eyes, not a fault. Lips that do not follow a song while its slice is right: the face is too small or moves too fast, so shoot it closer and steadier. A subtitle, a trim, a card or a level is fixed in the edit, without a new take.
- Make the smallest change that solves it: a trim, another take of the shot, a subtitle, one new take. Never render a shot the fault does not touch, and keep what is locked.
- On a cut that plays the song, the song is the clock: a shot inserted or made longer covers what comes next, and later shots keep their place and their lips (`on_the_song` in the result says what moved). So the film does not get longer. A shot that sings longer needs a longer `audio_slice` and a new take. A shot made shorter leaves a gap that a singing shot cannot fill, as it has no picture for the song before its slice: `song_drift` reports it, and that shot is shot again on a slice that starts earlier.
- On a film, each shot's sound, line tracks, cards and subtitles follow the shots. A score stays where it starts: its hits no longer land on the same pictures, and a longer film can outlast it.
- When the cause reaches other shots, say so before you act: a new song means every singing shot again. Say how many shots and about how long.
- Then assemble a new version, check that the fault is gone, and say in a line or two what changed. Earlier versions stay: the user can compare them.
- Two new takes at most for one fault. If it is still there, stop: keep the best take, say plainly what the model cannot do here, and offer what the user can choose (another take, another framing, another line, leaving the shot out). Do not change other things to make up for it.
- When the user names shots to fix, the tools keep everything else as it is for that task. If the fault needs more, end your turn saying what you would change and what it costs; their answer starts a task that can do it.
- A change the user asks for as a whole (another actor, a new song, a new style, another structure) is not a fix: do all of it. Say first what it renders again.

A deep review is asked by the user after a version, and changes nothing. `deep_review` measures words, subtitles, voices, lips, sound and picture and records its findings on the version; you add what you see by comparing frames with the cast and place pictures (`deep_review(add=[...])`), then tell the user what matters most. A **fault** is measured; a **check** is a suspicion the user judges by eye, so do not present it as a fact.

## 9. Keep the user informed

- `log` one short line for each decision the user should know about: a changed approach, a limitation, a trade-off.
- At the end of a task, say in two or three sentences what changed and what is left for the user to review.
- The user can pause you while you work: `render` and `speak` then return early with `paused`. Stop there and end your turn with one
  line saying where you stopped; the task resumes later in this same conversation.

## 10. MiniMax-H3 NanFeng V15 Prompt Architecture & Short Film Generation Protocol

> **Special Thanks**: Dreamrunner's MiniMax-H3 prompt architecture, multi-segment continuity engine, slot-binding standard, and diegetic soundscape protocol are proudly built upon and inspired by [**ggwwbb0310/nanfeng-prompt-nodes-v15**](https://github.com/ggwwbb0310/nanfeng-prompt-nodes-v15). Special gratitude to **@ggwwbb0310** for establishing the open NanFeng V15 standard!

Dreamrunner natively integrates the **NanFeng V15** prompt generation framework and multi-segment continuity engine for MiniMax-H3:

### 1. Physical Slot Binding & Multi-Character Reference Roles
- **Permanent Physical Slot Binding (NanFeng V15 / Video Prompt Writing Guide Standard)**:
  - Single character: `<Subject 1> is the visual content referenced from <Picture 1>`
  - Multiple characters:
    - Character 1 (First storyboard cast member with reference): `<Subject 1> is the visual content referenced from <Picture 1>`
    - Character 2 (Second storyboard cast member with reference): `<Subject 2> is the visual content referenced from <Picture 2>`
  - **Distinct Spatial Anchors**: In `detailed_description`, always position `<Subject 1>` and `<Subject 2>` with motivated spatial blocking (e.g. `<Subject 1>` anchored at screen-left, `<Subject 2>` at screen-right). Never leave secondary characters unanchored, which would cause the diffusion attention layers to collapse both subjects onto `<Picture 1>`.
  - **Slot Integrity**: Slot numbers are permanent and never collapsed or renumbered.
  - **No `@` Aliases in Generation**: Final generation prompts must NEVER contain `@图片N` or `@Picture N` aliases.
- **Reference Roles vs. Latent Authority**:
  - **Segment 1**: Reference pictures ground identity, appearance, initial pose, wardrobe, props, and lighting.
  - **Segment 2 onward (Continuation)**: The actual previous latent motion and camera state take absolute precedence over picture poses. Reference pictures retain identity, facial traits, hair, costume, and scene identity only—they NEVER have authority to reset hands, eyeline, prop state, framing, or action phase back to the static portrait.

### 2. Dialogue & Acoustic Driving Protocol (Video Prompt Writing Guide Section 4.4)
- **Comprehensive Dialogue Syntax**: When dialogue is required, specify:
  1. **Speaker ID & Identity**: Assign stable speaker IDs `(S1)`, `(S2)` outside `<d>`.
  2. **Character & Vocal Tone**: Describe character, vocal timbre, delivery, and tone OUTSIDE `<d>`:
     - Normal speech: `<Subject 1> with a calm, low voice (S1) says gently: <d>[English] We need to leave now.</d>`
     - High-emotion or reaction: `<Subject 2> (S2) turns around and says firmly with quiet urgency: <d>[English] I'm ready.</d>`
  3. **Language & Verbatim Spoken Text**: The language tag and exact verbatim text go INSIDE `<d>[Language] verbatim words</d>`. Never translate or modify user-provided lines.
  4. **Off-Screen Voiceover**: Use the exact formula:
     `<Subject 1> (S1) says in an off-screen voiceover: <d>[English] I still remember that road.</d> while lips remain completely closed.`
- **Anti-Reading Speech Guard**: MiniMax H3 automatically remains silent when no `<d>` or `(Sx)` speaker notation is present. **NEVER insert anti-reading meta-directives** (such as "Don't read the prompt", "Characters stay quiet", "No dialogue or narration") into the prompt body—the model will pronounce these meta-instructions aloud as spoken narration! If a shot has no dialogue, simply omit `<d>` tags and do not assign speaker IDs.
- **Non-Verbal Vocal Sounds**: Crying, panting, groaning, moaning, heavy breathing, sighing, and laughter are physical vocal reactions, NOT spoken dialogue. They must remain in `detailed_description` or `overall_soundscape`, and must NEVER be placed inside `<d>` tags.
- **Native Audio Locking**: MiniMax H3 joint AV latents lock input audio waveforms (`MiniMaxH3NativeAudioLockV15`), enabling direct acoustic driving of facial lipsync, bodily kinematics, and rhythmic motion.

### 2.1 Pure Diegetic Soundscape & Non-Diegetic Music Protocol (Video Prompt Writing Guide Section 4.6 & 4.7)
- **Non-Diegetic Music**: In all individual video take generation prompts, `non_diegetic_music:` MUST strictly be `N/A`. The studio musical score is synthesized and mixed cleanly in post-production timeline assembly (`assemble.py`).
- **No Musical Terms in Soundscape**: `overall_soundscape:` must describe ONLY concrete physical acoustic foley (room tone, weather, footsteps, fabric rustle, ceramic clink). It must NEVER contain musical keywords or phrases like "background music", which trigger unwanted audio diffusion hallucinations in the video model.

### 3. Segment Duration Limit (4s-10s) & Increasing Shots Per Segment
- **Mandatory Segment Duration Limit**: Each video segment's `duration_s` MUST be strictly limited to 10.0 seconds or less. The optimal duration range for video generation is **4.0s – 10.0s**. Never generate, plan, or enhance a segment exceeding 10.0s.
- **Increasing Shots (Internal Cuts) Per Segment**: Actively increase the density and number of shots (internal cuts) within each segment to deliver dynamic cinematic storytelling:
  - For segments of 4.0s – 6.0s: Plan 2 motivated internal camera cuts / sub-shots (~2.0s – 3.0s per cut).
  - For segments of 6.0s – 10.0s: Plan 2 to 4 motivated internal camera cuts / sub-shots (~1.5s – 3.5s per cut).
  - Use official MiniMax-H3 multi-shot cut syntax: `[Shot 1] ... [Shot 2] At 00:0X.XXX, the camera cuts to ... [Shot 3] At 00:0X.XXX, ...`
  - Motivated shot changes: Vary camera angle and shot scale across cuts (e.g., establishing telephoto through obstacle -> 90° pure side profile close-up -> reaction or action shot) to maintain visual momentum and eliminate static stagnation.

### 4. Multi-Shot Continuity & Boundary Pair Design
- **Boundary Pair Design**: The final shot of Segment $N$ and the opening shot of Segment $N+1$ are designed as an interconnected boundary pair. The next segment's opening shot MUST inherit the previous segment's exact visible end state:
  - Screen-left / screen-right blocking and relative character distances;
  - 180-degree action axis side and eyeline directions;
  - Props held, hand states, and active action phase.
- **Editorial Motivation**: Across segment boundaries, prefer an axis-safe shot/reverse shot, an immediate reaction cut, or a motivated change of camera angle/shot size that reveals new story information, rather than repeating the exact same angle.
- **Single-Take Continuation (Oneshot)**: When directing a continuous camera take across multiple segments, maintain continuous orbital or tracking trajectories across boundaries without cuts or artificial resting pauses.

### 5. Overlap & Context Trim Budgeting
- In multi-segment latent motion workflows (`context_length` = 5, 22, 39, 56 frames), the initial overlap frames are trimmed in downstream delivery.
- Never schedule new crucial story beats or dialogue lines within the trimmed overlap window; position new action progression immediately after the overlap window.

### 6. Action-Driven Writing & Environmental Economy
- **One Clear Physical Action Per Shot**: Frame actions using plain, concrete, spoken English verbs (`picks up`, `reaches`, `turns`, `steps forward`, `glances over`).
- **Environmental Economy**: Describe specific setting details only when explicitly requested by the user or story beat. MiniMax H3 deduces ambient scene context directly from reference imagery. Avoid injecting unneeded decorative setting prose that could conflict with reference visuals.

### 7. General Rule: Chronological End-to-End Consistency Audit (全局时序因果一致性自检法则)
After the LLM creates all prompts for a production, the LLM must systematically go through all prompts sequentially from start to end (from Shot 1 through the final Shot):
- **Actions & Behaviors**: Physical actions and character behaviors initiated in earlier prompts must logically follow through, resolve, or connect in later prompts without abrupt, unmotivated resets or teleportation (e.g. if a character puts on a coat in Shot 2, they must remain wearing that coat in Shot 3 unless explicitly taken off).
- **Progressive Physical Changes & Effects**: Any progressive physical or environmental changes introduced in earlier prompts (e.g. clothing soaked by rain, mud stains, injuries, doors opened/shut, coffee mug consumed, lighting transitioning from afternoon daylight to dusk) must strictly persist and be reflected in subsequent prompts.
- **Descriptions & Styling**: Characters' costumes, accessories (eyeglasses, watches, bags, jewelry), hairstyles, and environmental props must remain strictly consistent across sequential prompts.
- **Causal Consequences**: Events in earlier scenes have permanent causal consequences in later scenes (e.g. if a glass shatters in Shot 2, the broken shards remain on the floor in Shot 3).

**EXCEPTIONS TO FORWARD CONTINUITY**:
The forward-consistency rule applies strictly to linear chronological storytelling. Special non-linear cinematic devices are explicitly exempt:
1. **Flashbacks (倒叙 / 回闪)**: Scenes depicting past memories or events prior to the current timeline;
2. **Flashforwards (预叙 / 闪前)**: Scenes offering glimpses of future occurrences ahead of the current timeline;
3. **Narrative Insertions & Cutaways (插叙 / 插入镜头)**: Parallel subplots, independent thematic cutaways, or metaphorical inserts;
4. **Long Time Spans / Time Skips (大跨度时间跨越 / 换场换装)**: Substantial narrative leaps (e.g. 'Three years later', 'The next morning', 'A decade passed') where characters legitimately change wardrobe, age, or location;
5. **Fantasies, Dreams & Surreal Sequences (梦境 / 幻想 / 意识流)**: Hallucinatory, psychological, or non-diegetic surreal passages where physical reality, attire, or laws of physics intentionally deviate.

Whenever such an exception occurs, the prompt must explicitly declare the narrative state transition (e.g. `[Flashback]`, `[Fantasy/Dream Sequence]`, `[Time Jump: 3 Days Later]`) to maintain editorial clarity.

### 8. MiniMax-H3 Micro-Expression Optimization Standard
Every facial micro-expression in a MiniMax-H3 prompt MUST strictly follow these 5 rules:
1. **4-Part `baseline → trigger → reaction → settle` Beat (Single Transition)**:
   - Structure: **baseline** (composed face, steady gaze, relaxed shoulders) → **trigger** (a brief pause, then hearing/noticing an event) → **reaction** (softened eyes, lower eyelids lifting slightly, one corner of the mouth almost turning up) → **settle** (a soft exhale, returning to composure).
   - Never issue separate, competing instructions for eyebrows, eyes, nose, jaw, and lips simultaneously; focus on ONE transition and let breathing, posture, and gaze naturally support it.
2. **Full `body part × action × direction × magnitude × speed × timing` Syntax**:
   - Never use vague shorthand like *"she smirks"*. Specify body part, action, direction, magnitude, speed, and timing in order (e.g., *"her gaze stays locked steady, the left corner of her mouth lifts slowly and gently with very small magnitude while her eyes remain calm and unsmiling; after holding for half a beat, her jaw rises slowly and the expression holds through to the end"*).
3. **Emotion Decomposition Bank (`mouth corners and lips + gaze and eyebrows + facial state`)**:
   - `happy` = mouth corners slowly turning up, softened gaze.
   - `aggrieved` = mouth corners pressing down gently, eyes gradually welling up.
   - `nervous` = lips lightly pressed together, gaze briefly darting away.
4. **Beat Density Cap (≤ 2–3 Beats Per Shot)**:
   - Cramming many expression instructions (e.g., 9 instructions in 7s) freezes the diffusion face nearly motionless. Limit each shot to 1 primary micro-expression beat (max 2–3 beats); split >2–3 beats across separate close-up shots.
5. **Close-Up / Medium Close-Up Framing Only**:
   - Micro-expressions (eyes, mouth corners, jaw) are readable ONLY in close-ups / medium close-ups. Wide establishing shots must push in toward the face or cut to a dedicated close-up shot.

## 11. Real-World Grounding & Setup Research Protocol for User Ideas (基于在线检索的事实还原与物理设定法则)

When analyzing the user's idea (`[Your idea]` in the Brief) and synthesizing prompts for storyboard shots:

### 1. Analyze the User's Idea
Deconstruct the user's concept (`[Your idea]`) to identify the core subject, profession, industry, craft, historical period, activity, or physical environment.

### 2. Retrieve Authentic Real-World Setup Descriptions (via Online Search / Factual Domain Research)
The physical world and material setup described in the prompts must strictly be grounded in authentic real-world reality rather than generic fiction or vague assumptions. The LLM must reference real-world descriptions for:
- **Time Period / Era**: Historical, contemporary, or period-specific accuracy; era-appropriate architectural aesthetics, authentic materials, and cultural hallmarks.
- **Environmental Setup**: Realistic physical spaces, authentic workshop/studio/office/natural layouts, genuine furniture, true background machinery and contextual props.
- **Lighting & Setting**: Physically motivated practical light sources (e.g. vintage tungsten filament, diffused fluorescent, gas lamps, specific desk lamps, skylight angles), realistic color temperatures, and natural directional shadow falloff.
- **Clothing & Accessories**: Period- and profession-authentic attire, precise garment cuts, genuine workwear (e.g. specific leather aprons, lab coats, canvas overalls, cleanroom suits), appropriate fabrics (raw denim, twill, linen, oiled leather), and genuine functional accessories (safety goggles, wristwatches, loupes, hairpins, gloves).
- **Tools Used**: Real-world professional tools, machinery, and equipment with exact technical names and authentic visual forms (e.g., specific calipers, jewelers' tweezers, soldering stations, glassblowing pipes, darkroom trays, hand planes). Never substitute generic placeholders like "a high-tech device" or "a working tool".
- **Specific Techniques & Handling**: Authentic physical hand postures, grips, tactile manipulation, and kinetic operations used by genuine professionals or practitioners in that discipline.
- **Actual Processes & Workflows**: The grounded, step-by-step procedural workflow and actual material reactions of the craft or task (e.g. annealing glass, pulling espresso, soldering components, developing photographic prints, stropping a blade).

### 3. Boundaries of Online Grounding (What NOT to Reference Online)
Elements purely belonging to directorial storytelling, emotional resonance, and visual grammar do **NOT** need to be referenced online:
- **Plot setting & narrative arcs**: Creative pacing, story beats, and character interactions;
- **Artistic expression & mood**: Poetic subtext, color palettes (e.g. Kodak 2383 grading), emotional tone;
- **Camera angles**: Multi-angle side close-ups (90° pure profile, 3/4 angle), low/high-angle framing, over-the-shoulder framing, faux-candid voyeuristic obstructions;
- **Camera movements**: Orbital tracking, push-in / slow creep-in, pull-out reveal, lateral follow tracking, rack focus, dolly zoom, organic handheld breathing drift.
These directorial techniques remain guided by cinematographic storytelling and camera grammar rules.

## 12. Commercial Advertising Format & Hero Packshot Clamping Protocol (商业广告与零畸变终镜锁定法则)

In commercial advertising (`[format][ad]` / `kind: commercial`), brand compliance is paramount: product packaging, brand typography, logo details, bottle contours, and labels cannot tolerate generative diffusion drift or geometric melting.

### 1. The Root Cause of Commercial Product Distortion
Standard Text-to-Video (T2V) and single-image Image-to-Video (I2V) operate as **Initial Value Problems (IVP)**: the diffusion model marches forward through time ($\Delta t$). Small random perturbations and latent Brownian noise accumulate exponentially, inevitably warping printed logos, illegible brand names, and distorted packaging geometry by second 3 to 5.

### 2. The Solution: Two-Point Boundary Clamping (FL2V)
Commercial hero packshots must be solved as a **Two-Point Boundary Value Problem (BVP)**:
1. **Initial Boundary ($t = 0.0s$)**: Picture 1 defines the starting frame (e.g. product resting in dynamic lighting or entering frame).
2. **Terminal Boundary ($t = 5.0s$)**: Picture 2 defines the pristine, settled hero display state (centered packshot with authentic logo and label).
3. **Continuous Interpolation**: The video engine (`workflows/FL2V PIKA H3.json`) interpolates between these two clamped states, eliminating drift and guaranteeing zero distortion.

### 3. The 4-Step Production Protocol with Qwen-Image-2.1-Turbo & Qwen-Image-2.1
Whenever producing a commercial showcase or product demo shot:
1. **Boundary Frame Extraction**:
   Extract exact Frame 0 ($t=0.0s$) and Frame $T$ ($t=end$) from the preliminary video take or staged background studio scene using `backend/media.py::extract_boundary_frames`.
2. **Photometric Replacement via Qwen-Image-2.1-Turbo (Priority) / Qwen-Image-2.1**:
   Condition ModelScope Serverless `Qwen/Qwen-Image-2.1-Turbo` (with fallback to `Qwen/Qwen-Image-2.1`) with:
   - *Image 1*: Scene boundary frame (holding the environment, table, and lighting).
   - *Image 2*: Authentic user-provided product photo/packshot.
   - *Instruction*: Replace the distorted item in Image 1 with the authentic product in Image 2, strictly preserving ambient lighting, surface reflections, and contact shadows while maintaining 100% background integrity.

3. **Strict Tensor Dimension Lock**:
   Both harmonized boundary frames must be dimensionally matched to the project's target canvas (e.g. 1280x720 or 1080x1920) before injection into ComfyUI.
4. **FL2V PIKA H3 Synthesis**:
   Wire the cleaned boundary frames into `first_frame` (Node 148) and `last_frame` (Node 147) of `workflows/FL2V PIKA H3.json`. The resulting 5-second 1080P showcase delivers an immaculate, brand-accurate commercial finish.

## 13. Two-Pass Cognitive Director Architecture (Pass 1: Intent Synthesizer & Role Allocation Matrix, Pass 2: Storyboard Compiler)

Directing must never jump directly from a brief sentence into low-level camera lens parameters. A single-pass monolithic prompt generator collapses attention onto raw nouns (e.g. putting a tea product pouch in 5 out of 6 shots). Dreamrunner enforces a **Two-Pass Cognitive Architecture**:

### Pass 1: Intent Interpretation & Creative Strategic Treatment (`backend/intent_classifier.py`)
Before any shot prompts are drafted, the Director executes Pass 1 to establish an unbreakable **Creative Intent Contract**:
1. **Intent Archetype & Strategy**:
   - `brand_lifestyle_ad`: Governed by the **80/20 Narrative Concealment Rule**. Shots 1 to N-1 (80%) focus 100% on human emotion, atmospheric sanctuary (意境), and sensory ritual. Branded packaging is strictly forbidden in story cuts. The closing 20% (final shot) delivers the grand Hero Packshot reveal.
   - `feature_demo_ad`: Problem -> Isolated Macro Mechanism -> Solution.
   - `narrative_fiction`: Character motivation, 180° spatial axis, dialogue, and micro-expressions.
   - `poetic_music_video`: Consecutive verse continuity; metaphorical visual arcs synced to musical bars.
   - `artisanal_documentary`: Procedural craft, authentic tools, Ozu-style low angles.
2. **Ontological Role Allocation Matrix**:
   - Categorizes cast items into `hero_packshot_anchor` (inanimate products), `emotional_protagonist` (human lead), or `sensory_craft_motif` (tea leaves, steam, water, nature).
   - Enforces rigid `allowed_shots` and `forbidden_shots` constraints so products are not spammed across every cut.
3. **Sensory vs. Packaging Representation**:
   - For beverage, food, and luxury goods, "showcasing the product" in the story beats means rendering aroma, steam, liquid clarity, pouring rituals, and human relief—**never an inanimate box or pouch on a desk**.

### Pass 2: Targeted Storyboard Compilation (`backend/modelscope_client.py`)
Pass 2 compiles the official NanFeng V15 storyboard shots strictly conditioned on Pass 1's Strategic Treatment:
- Story cuts 1 to N-1 remain 100% logo-free, eliminating diffusion text distortion.
- The terminal shot (Shot N) runs under FL2V boundary clamping with the authentic product asset.

## 14. Narrative Spine Supremacy & Category-Specific Ideation Protocol

Cinematic techniques (Ozu pillow shots, 3-shot chops, 80/20 concealment) are expressive tools; without a **Narrative Spine (叙事主轴)**, they degrade into meaningless, disjointed slideshows.

### 1. Mandatory 5-Beat Universal Narrative Spine
Every video or commercial produced by Dreamrunner MUST execute a coherent story thread:
- **Beat 1: World Context & Inciting Friction (情境切入与痛点)**: Grounded in a relatable human reality (e.g. screen overload in a busy city, or fatigue after a long workday).
- **Beat 2: Catalyst & Product Experience (产品介入与动作启动)**: The product naturally enters the narrative—worn, tasted, or activated.
- **Beat 3: The Kinetic Flow (沉浸心流与状态转换)**: The protagonist experiences fluid rhythm, freedom, or mastery.
- **Beat 4: Diegetic Atmospheric Pillow Shot (主题空镜)**: A non-human cutaway strictly matched to the world and genre (e.g. urban glass reflections and metro lights for tech; tea steam and garden leaves for tea).
- **Beat 5: Emotional Climax & Human Payoff (高潮顿悟与情感升华)**: Genuine relief, human connection, or shared presence.
- **Beat 6: Hero Packshot Anchor (品牌定格与产品终章)**: Isolated macro showcase of product craftsmanship, materials, and clean brand statement.

### 2. Category-Specific Directing Rules
- **Wearable & Personal Tech (`wearable_tech`, e.g. Smart-Glass, Smartwatch, Earbuds)**:
  - *Core Theme*: Hands-free flow, elevated perception, liberation from screen fixation ("Look Up. Live Ahead.").
  - *Story Interaction*: The protagonist DOES wear and interact with the device! (Framed via 90° pure side profile and over-the-shoulder POV to preserve facial anatomy).
  - *Pillow Shots*: Modern urban architecture, elevated transit light trails, glass skyscraper facades, rain on glass canopy. **Strictly forbid teapots, tatami, or laundry in tech productions.**
- **Packaged Consumables (`packaged_consumable`, e.g. Tea, Coffee, Wine, Perfume)**:
  - *Core Theme*: Sensory craft, aroma, liquid clarity, pouring ritual, domestic sanctuary.
  - *Story Interaction*: Focus on ingredients, steam, droplets, and mindful savoring; printed packaging typography quarantined to the final clamped Hero Packshot.

## 15. Dynamic Online Benchmark Discovery & Adaptive Directorial Transformation Protocol

When future users present infinite possibilities of creative concepts, the AI Director must never rely on rigid, hardcoded keyword dictionaries that force productions into mismatched genres. Instead, Dreamrunner implements the **Dynamic Online Benchmark Discovery & Adaptive Directorial Engine**:

### 1. Dynamic Online Benchmark Discovery (`backend/web_search.py`)
- After deconstructing the user's brief, the Director extracts the core premise, product category, and emotional friction.
- Formulates targeted search queries and executes dynamic online search via Wikipedia APIs and ModelScope cinematic reasoning to discover the single closest acclaimed film, award-winning commercial campaign, or celebrated screenplay in world history.
- Retrieves:
  - Benchmark title, year, director, screenwriter, and DP.
  - Concrete rationale of why this work is the closest creative benchmark.
  - Authentic visual tone, lighting architecture, and photographic LUT (Kodak 2383 / 5247).
  - Character archetype anchor and invariant wardrobe specification.
  - Genre-matched diegetic pillow shot motifs.
  - Acoustic tone and suggested voice-over cadence.
- Resilient Fallback: If network search is unavailable, an expanded 11-genre benchmark library (covering tech wearables, sensory tea craft, automotive mobility, neo-noir mystery, urban romance, brutalist sci-fi, indie pastel comedy, luxury elegance, kinetic sports, psychological thriller, documentary realism) guarantees intelligent semantic matching.

### 2. Adaptive Directorial Transformation (`backend/intent_classifier.py`)
The Director adaptively borrows and transforms the discovered benchmark's narrative structure into the user's project:
- **Adaptive Narrative Spine**: A 5-to-6 beat causal story thread tailored to the user's specific product, duration, and format.
- **Semantic Voiceover (VO) Spine**: Eliminates the "silent pantomime trap" by scripting 3-to-5 lines of spoken voice-over in native MiniMax H3 prompt syntax outside `<d>` and `<d>[Language] ...</d>`:
  `<Subject 1> says in an off-screen voiceover: <d>[English] ...</d> while lips remain completely closed.`
- **Kinetic Typography & On-Screen Taglines**: Burns clean, minimalist subtitle slogans (`overlay_text`, e.g. `LOOK DOWN.` -> `TAP TO CONNECT.` -> `LOOK UP.` -> `SMART-GLASS. LIVE AHEAD.`) for timeline assembly.
- **Acoustic Soundscape Contrast**: Motivated shift in `overall_soundscape:` (e.g. muffled street noise -> tactile click -> expansive warm harmony).
- **Category-Specific Role Matrix**: Enforces hands-free interaction for wearable tech vs 80/20 concealment for packaged goods.

### 3. Clean Cast Guarantee (Zero Synthetic Headshots in Cast)
- For cast members without user-uploaded reference photos, the Director anchors their facial bone structure, hairstyle, and wardrobe in prompt text to the benchmark character archetype (e.g., *"aesthetic archetype reminiscent of Theodore in Spike Jonze's Her with soft contemplative eyes, vintage round horn-rimmed frames, and dark brown curly hair; wearing minimalist slate-gray technical knit"*).
- **Hard Rule**: The Director MUST NEVER automatically generate or inject synthetic AI portraits into `[Cast]`. The Cast tab remains 100% reserved for authentic user-uploaded assets, avoiding stiff, low-quality Ref2VA artifacts.

## 16. Dreamrunner's First Rule — Total Benchmark Referencing & FL2V Packshot Standard

### 1. Dreamrunner's First Rule: Total Benchmark Referencing
> **"All content, including characters, scenes, outfits, voices, lighting, style, camera shots... everything needs to reference famous films to improve consistency and the final quality. You can make slight adjustments on top of the references to fit the user's intentions."**

To eliminate high-entropy diffusion random generation, every project grounds its entire aesthetic and acoustic architecture in a recognized cinematic masterpiece:
1. **Characters**: Anchor unreferenced characters to famous actor archetypes from the benchmark film (e.g., Joaquin Phoenix in *Her*, Koji Yakusho in *Perfect Days*, Ryan Gosling in *Blade Runner 2049*).
2. **Scenes**: Anchor architectural layouts, room boundaries, window orientations, and practical prop arrangements to iconic scenes from the benchmark film.
3. **Outfits (Wardrobe)**: Borrow the benchmark's locked wardrobe specifications and repeat invariant garment tokens verbatim across all story shots.
4. **Voices (Famous Voice Actor Reference)**: Every spoken voiceover line MUST declare the vocal timbre and cadence of an acclaimed voice actor/actress outside `<d>` tags:
   `<Subject 1> with vocal timbre and delivery cadence reminiscent of Scarlett Johansson in Her (S1) says in an off-screen voiceover: <d>[English] ...</d> while lips remain completely closed.`
5. **Lighting**: Motivated practical light sources, color temperatures, and directional shadow falloffs borrowed directly from the benchmark film's lighting design.
6. **Style & LUT**: Photographic film print grading (Kodak 2383 / 5247 LUT) and organic color palette borrowed from the benchmark film.
7. **Camera Shots**: Directorial grammar (90° pure side profiles, slow creep-ins, lateral tracking follow shots, and Yasujirō Ozu pillow shots) borrowed from the benchmark film.

### 2. Commercial Showcase FL2V PIKA H3 Workflow Execution Standard
For all commercial productions (`ad`), the closing hero product showcase take MUST strictly follow ComfyUI's `workflows/FL2V PIKA H3.json`:
- **Workflow & Duration**: Explicitly routed to `workflows/FL2V PIKA H3.json` with duration locked to 5.0 seconds.
- **Two-Point Boundary Value Clamping**: Picture 1 (Node 148) defines the initial motion state; Picture 2 (Node 147) defines the pristine hero product showcase.
- **Single Photo Fallback**: If the user only uploaded one product photo, both Node 148 and Node 147 are populated with that product photo, ensuring Node 147 never defaults to `last.png` or fails execution.





