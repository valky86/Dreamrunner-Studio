# Dreamrunner Real-World Setup & Adaptive Cinematic Benchmark Search Utility
# Analyzes the user's idea [Your idea] to:
# 1. Ground physical setups (era, tools, techniques, materials, lighting) via online encyclopedia search.
# 2. Dynamically search online for the closest benchmark film, acclaimed commercial campaign, or screenplay,
#    enabling the AI Director to adaptively borrow narrative structure, visual tone, and character archetypes.
from __future__ import annotations

import json
import logging
import re
import urllib.parse
from typing import Any
import requests

from .config import config

logger = logging.getLogger("web_search")

HEADERS = {
    "User-Agent": "Dreamrunner-Director/2.0 (Autonomous Cinematic Production System; mailto:contact@dreamrunner.local)"
}


def extract_search_keywords(idea_text: str, max_terms: int = 4) -> list[str]:
    """Extracts distinctive subject, craft, era, product, or technical keywords from the idea."""
    if not idea_text:
        return []

    # Clean punctuation and split into segments
    cleaned = re.sub(r"[\r\n\t]+", " ", idea_text).strip()

    # Filter out common conversational phrases and narrative filler
    stop_phrases = [
        "创意你来想", "需要有意境", "需要展示产品", "制作一个", "写个脚本", "做个广告", "帮我设计",
        "拍摄一个", "生成一段", "短片", "视频", "故事", "画面", "主角", "呈现", "风格", "展示",
        "30-second", "30s", "commercial", "advertisement", "spot", "video", "film", "movie",
        "create", "make", "showcase", "cinematic", "storyboard"
    ]
    for sp in stop_phrases:
        cleaned = re.sub(re.escape(sp), " ", cleaned, flags=re.IGNORECASE)

    stop_words = {
        "a", "an", "the", "in", "on", "at", "to", "for", "of", "with", "by", "from",
        "and", "or", "is", "are", "was", "were", "be", "been", "has", "have", "had",
        "about", "story", "music", "video", "film", "movie", "scene", "showing", "shows",
        "shot", "shots", "make", "create", "character", "protagonist", "woman", "man",
        "girl", "boy", "person", "someone", "one", "like", "very", "high", "quality",
        "一个", "讲述", "关于", "视频", "故事", "画面", "主角", "电影", "镜头", "呈现", "风格",
        "需要", "想要", "做个", "帮我", "设计", "广告", "产品"
    }

    terms: list[str] = []

    # Extract Chinese words/compounds (2 to 8 characters)
    zh_matches = re.findall(r"[\u4e00-\u9fff]{2,8}", cleaned)
    for m in zh_matches:
        if m not in stop_words and len(m) >= 2 and m not in terms:
            terms.append(m)

    # Extract English key terms
    en_words = re.findall(r"\b[A-Za-z0-9\-]{3,25}\b", cleaned)
    for w in en_words:
        w_lower = w.lower()
        if w_lower not in stop_words and w not in terms:
            terms.append(w)

    return terms[:max_terms] or [cleaned[:30].strip()]


def query_wikipedia(term: str, lang: str = "en", timeout: int = 5) -> dict[str, Any] | None:
    """Queries Wikipedia for authentic factual summaries of a craft, tool, film, or setup."""
    if not term or not term.strip():
        return None
    try:
        search_url = (
            f"https://{lang}.wikipedia.org/w/api.php?action=query&list=search&srsearch="
            f"{urllib.parse.quote(term)}&utf8=&format=json"
        )
        resp = requests.get(search_url, headers=HEADERS, timeout=timeout)
        if resp.status_code != 200:
            return None
        data = resp.json()
        search_results = data.get("query", {}).get("search", [])
        if not search_results:
            return None

        top_title = search_results[0].get("title", "")
        if not top_title:
            return None

        # Fetch page summary for clean factual text
        summary_url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(top_title)}"
        s_resp = requests.get(summary_url, headers=HEADERS, timeout=timeout)
        if s_resp.status_code == 200:
            s_data = s_resp.json()
            extract = s_data.get("extract", "").strip()
            if extract:
                return {
                    "title": top_title,
                    "summary": extract,
                    "url": s_data.get("content_urls", {}).get("desktop", {}).get("page", "")
                }

        # Fallback to snippet from search result
        snippet = re.sub(r"<[^>]+>", "", search_results[0].get("snippet", "")).strip()
        return {
            "title": top_title,
            "summary": snippet,
            "url": f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(top_title)}"
        }
    except Exception as e:
        logger.debug(f"Wikipedia search failed for {term} ({lang}): {e}")
        return None


def search_real_world_setup(idea_text: str) -> dict[str, Any]:
    """Analyzes user idea and retrieves factual setup descriptions (era, environment, tools, techniques)."""
    if not idea_text or not idea_text.strip():
        return {"grounded": False, "references": [], "context_summary": ""}

    keywords = extract_search_keywords(idea_text)
    references = []

    for kw in keywords:
        has_zh = any("\u4e00" <= ch <= "\u9fff" for ch in kw)
        lang = "zh" if has_zh else "en"

        res = query_wikipedia(kw, lang=lang)
        if not res and lang == "zh":
            res = query_wikipedia(kw, lang="en")

        if res and res.get("summary"):
            references.append(res)
            if len(references) >= 3:
                break

    if not references:
        return {"grounded": False, "references": [], "context_summary": ""}

    summary_parts = [f"• {ref['title']}: {ref['summary']}" for ref in references]
    return {
        "grounded": True,
        "keywords": keywords,
        "references": references,
        "context_summary": "\n".join(summary_parts)
    }


# Curated benchmark film cinematic profiles mapped by narrative genre and tone
CINEMATIC_BENCHMARKS: dict[str, dict[str, Any]] = {
    "sleek_tech_minimalism": {
        "category": "Contemporary Tech Minimalism / High-Precision Digital Lifestyle / Smart Wearables",
        "benchmark_film": "Spike Jonze's Her (2013) / Apple Industrial Design Aesthetic / Alex Garland's Ex Machina (2014)",
        "director_dp": "Hoyte van Hoytema / Spike Jonze / Rob Hardy",
        "screenwriter": "Spike Jonze",
        "famous_actor_reference": "Joaquin Phoenix (Theodore) and Rooney Mara in Spike Jonze's Her",
        "voice_actor_reference": "Scarlett Johansson in Her (warm, intimate, breathy conversational vocal fry with gentle presence) or Joaquin Phoenix (quiet, contemplative, thoughtful baritone)",
        "scene_staging_reference": "Minimalist sun-drenched Los Angeles high-rise apartment and elevated glass pedestrian skybridge from Her, floor-to-ceiling windows, light maple wood desk, diffused natural daylight",
        "why_closest": "Pioneered seamless, elegant near-future personal technology where human presence and hands-free flow replace handheld screen fixation.",
        "narrative_treatment_borrowing": "Protagonist moves from claustrophobic digital distraction into spatial serenity and elevated city perception.",
        "lighting": "High-key crisp natural daylight, subtle cool LED architectural accents, twilight cyan-and-amber balance, clean diffused reflections",
        "palette_and_lut": "Clean modern anamorphic, neutral cool slate grays, warm natural skin tones, precise specular highlights on titanium and glass (Kodak 2383 LUT)",
        "character_archetype": "Focused urban creator / professional / technologist reminiscent of the aesthetic archetype of Theodore in Spike Jonze's Her (soft contemplative gaze, vintage round horn-rimmed frames, effortless poise)",
        "locked_wardrobe": "Minimalist slate-gray technical knit over crisp white inner crewneck, tailored charcoal chinos, sleek matte titanium timepiece",
        "pillow_shot_motifs": [
            "Sleek geometric glass skyscraper facade reflecting drifting dusk clouds and ambient city glow",
            "Clean modern architectural desk surface catching soft horizontal window light next to minimalist hardware",
            "Raindrops sliding across an elevated metro train window with blurred city light streaks",
            "Overhead perspective of clean crosswalk lines and wet asphalt reflecting twilight city neon"
        ],
        "directorial_grammar": "90° pure side profile close-up, smooth lateral dolly track, over-the-shoulder gaze, seamless match-cuts, elegant camera glide",
        "suggested_voiceover_tone": "Warm, introspective, conversational, understated confidence with quiet optimism."
    },
    "sensory_tea_and_craft": {
        "category": "Sensory Ritual / Mindful Tea Craft / Meditative Naturalism",
        "benchmark_film": "Wim Wenders' Perfect Days (2023) / Yasujirō Ozu's Good Morning (1959) / Suntory Oolong Tea Commercial Campaigns",
        "director_dp": "Wim Wenders / Franz Lustig / Yasujirō Ozu / Yuh-wei Peng",
        "screenwriter": "Wim Wenders / Takuma Takasaki",
        "famous_actor_reference": "Koji Yakusho (Hirayama) in Wim Wenders' Perfect Days / Chishū Ryū in Yasujirō Ozu's Good Morning",
        "voice_actor_reference": "Koji Yakusho in Perfect Days (deeply grounded, serene, warm gravelly baritone with peaceful unhurried cadence) or David Attenborough (reverent, gentle nature narrator)",
        "scene_staging_reference": "Traditional sunlit tatami tea room with shoji screens opening onto a mossy rain garden from Perfect Days / Tokyo Story, low dark walnut table, handcrafted ceramic gaiwan, glass water kettle",
        "why_closest": "Masterclass in sensory appreciation, ritual mindfulness, and connecting physical craft to human sanctuary without overt commercial aggression.",
        "narrative_treatment_borrowing": "Arrival from noisy world -> unhurried preparation ritual -> sensory taste and release -> clean brand culmination.",
        "lighting": "Soft natural daylight filtered through paper screens, warm morning window rays with floating dust motes, gentle organic wood bounce",
        "palette_and_lut": "Natural earthy greens, warm terracotta clay, amber liquid warmth, delicate film halation, organic tonal rolloff",
        "character_archetype": "Mindful urban professional or quiet artisan, gentle observant eyes, unhurried posture, soft relaxed smile upon savoring",
        "locked_wardrobe": "Unbleached organic linen shirt with rolled cuffs, relaxed dark cotton trousers, minimalist wooden wrist mala or vintage leather watch",
        "pillow_shot_motifs": [
            "Ceramic teapot on low wooden table with gentle rising steam curling against rice paper screen",
            "Single droplet of morning dew trembling on dark green tea garden leaf before falling",
            "Sunlight slowly moving across natural wooden tatami floorboards in absolute silence",
            "Pure mountain spring water slowly dripping into a carved dark stone basin"
        ],
        "directorial_grammar": "Locked-off low-angle tatami shots, unhurried cutting rhythm (3-shot chop on water/pour), lingering atmospheric pauses, tactile macro close-ups",
        "suggested_voiceover_tone": "Calm, breathy, meditative, gentle cadence with restorative presence."
    },
    "noir_detective": {
        "category": "Neo-Noir / Psychological Mystery / Archive Investigation",
        "benchmark_film": "David Fincher's Zodiac (2007) / Seven (1995)",
        "director_dp": "David Fincher / Harris Savides / Darius Khondji",
        "screenwriter": "James Vanderbilt / Andrew Kevin Walker",
        "famous_actor_reference": "Jake Gyllenhaal (Robert Graysmith) and Mark Ruffalo in David Fincher's Zodiac",
        "voice_actor_reference": "Jake Gyllenhaal in Zodiac (focused, weary, analytical, measured pacing with suppressed intensity) or Edward Norton in Fight Club",
        "scene_staging_reference": "Cluttered late-night newspaper archive office from Zodiac, dark mahogany desk under single green banker's lamp, Venetian blinds casting horizontal shadows",
        "why_closest": "Exemplary visual tension, obsessive procedural investigation, and moody atmospheric lighting.",
        "narrative_treatment_borrowing": "Intricate clue discovery -> mounting psychological pressure -> solitary breakthrough in late-night archive.",
        "lighting": "Low-key, motivated practical tungsten desk halogen lamps, muted green-tinted shadows, desaturated amber pools",
        "palette_and_lut": "Kodak 2383 cinematic print LUT, deep shadow rolloff, subtle halation, desaturated warm amber and olive tones",
        "character_archetype": "Weary, sharp-featured protagonist reminiscent of the aesthetic archetype of Jake Gyllenhaal in Zodiac, disheveled dark hair, focused gaze, light stubble shadow",
        "locked_wardrobe": "Wrinkled pale cream Oxford button-down shirt with rolled sleeves, loosened knit tie, dark wool trousers, vintage mechanical wristwatch",
        "pillow_shot_motifs": [
            "Rain dripping down Venetian blinds casting horizontal shadow slashes across dark mahogany desk",
            "Ticking vintage circular wall clock under faint green fluorescent glow",
            "Steaming black coffee mug resting on dark wood next to scattered handwritten legal pads"
        ],
        "directorial_grammar": "90° pure side profile close-up, clinical slow creep-in push, voyeuristic framing through frosted glass partitions, unposed natural micro-actions",
        "suggested_voiceover_tone": "Gravelly, world-weary, analytical, rhythmic cadence."
    },
    "urban_romance_melancholy": {
        "category": "Urban Solitude / Poetic Romance / Melancholy Memory",
        "benchmark_film": "Wong Kar-wai's In the Mood for Love (2000) / Chungking Express (1994)",
        "director_dp": "Wong Kar-wai / Christopher Doyle / Mark Lee Ping-bing",
        "screenwriter": "Wong Kar-wai",
        "famous_actor_reference": "Tony Leung Chiu-wai (Chow Mo-wan) and Maggie Cheung in Wong Kar-wai's In the Mood for Love",
        "voice_actor_reference": "Tony Leung Chiu-wai in In the Mood for Love (whispered, velvety, melancholic, intimate romantic pauses) or Faye Wong in Chungking Express",
        "scene_staging_reference": "Rain-slicked Hong Kong stone alleyway under glowing amber noodle stall lamp from In the Mood for Love, narrow retro apartment hallway with vertical striped wallpaper",
        "why_closest": "Iconic romantic longing, neon-soaked rain alleys, and tactile poetic glances.",
        "narrative_treatment_borrowing": "Fleeting glance in rain -> unexpressed inner yearning -> lingering emotional resonance.",
        "lighting": "Rich practical neon red and emerald green lights, high-contrast chiaroscuro, soft diffused lamp glow, reflective wet surfaces",
        "palette_and_lut": "Kodak 5247 saturated warm film hues, step-printed subtle motion blur, dreamy analog softness, rich crimson and amber tones",
        "character_archetype": "Refined, introspective figure reminiscent of the aesthetic archetype of Tony Leung / Maggie Cheung, sleek combed-back dark hair, quiet melancholic micro-expressions",
        "locked_wardrobe": "Impeccably tailored vintage trench coat over high-collar dark knit, clean silhouette, delicate classic wristwatch",
        "pillow_shot_motifs": [
            "Rain-slicked alleyway reflecting neon signs in puddles, gentle wind rippling the surface",
            "Noodle steam swirling under warm overhead streetlamp in misty evening air",
            "Slowly spinning ceiling fan in a dimly lit retro room, casting lazy shadows",
            "Raindrops sliding slowly down subway window with blurred city light streaks"
        ],
        "directorial_grammar": "Faux-candid telephoto compression (85mm/135mm), shooting through doorway cracks or curtains, step-printed slow motion, lingering side profile",
        "suggested_voiceover_tone": "Poetic, intimate, whispered monologue, lingering pauses."
    },
    "scifi_cyberpunk_brutalist": {
        "category": "Sci-Fi / Cyberpunk / Dystopian Monumentalism",
        "benchmark_film": "Denis Villeneuve's Blade Runner 2049 (2017) / Dune (2021)",
        "director_dp": "Denis Villeneuve / Roger Deakins / Greig Fraser",
        "screenwriter": "Hampton Fancher / Michael Green",
        "famous_actor_reference": "Ryan Gosling (Officer K) and Ana de Armas in Denis Villeneuve's Blade Runner 2049",
        "voice_actor_reference": "Ryan Gosling in Blade Runner 2049 (low-frequency resonance, flat laconic delivery, quiet stoic authority)",
        "scene_staging_reference": "Monumental brutalist concrete apartment corridor and amber-fogged Las Vegas ruins from Blade Runner 2049, single geometric beam of light cutting through haze",
        "why_closest": "Monumental scale, atmospheric fog, stark brutalist architecture, and existential human questions.",
        "narrative_treatment_borrowing": "Solitary journey across vast dystopian expanse -> discovery of delicate organic memory -> quiet resolve.",
        "lighting": "Volumetric amber fog, monochromatic neon wash, brutalist geometric rim lighting, high-contrast silhouette",
        "palette_and_lut": "Deakins low-saturation contrast, cyan and burnt orange separation, clean digital grain, deep blacks",
        "character_archetype": "Stoic, resolute figure reminiscent of the aesthetic archetype of Officer K in Blade Runner 2049, sculpted jawline, quiet observant eyes",
        "locked_wardrobe": "High-collar shearling-lined waxed canvas coat, minimalist dark technical knit, utilitarian boots",
        "pillow_shot_motifs": [
            "Heavy rain streaming down geometric glass facade with distant amber city haze",
            "Blinking status indicator on a minimalist brutalist console, soft blue glow",
            "Dust particles suspended in a single shaft of geometric sunlight cutting through darkness"
        ],
        "directorial_grammar": "Orbital arc tracking, slow pull-out reveal against monumental architecture, rear follow shot through misty corridors",
        "suggested_voiceover_tone": "Deep, resonant, measured, philosophical weight."
    },
    "luxury_commercial_elegance": {
        "category": "Luxury Brand / High Fashion / Sensory Elegance",
        "benchmark_film": "Paolo Sorrentino's The Great Beauty (2013) / Luca Guadagnino's I Am Love (2009)",
        "director_dp": "Paolo Sorrentino / Luca Bigazzi / Yorick Le Saux",
        "screenwriter": "Paolo Sorrentino / Umberto Contarello",
        "famous_actor_reference": "Toni Servillo in Paolo Sorrentino's The Great Beauty / Tilda Swinton in Luca Guadagnino's I Am Love",
        "voice_actor_reference": "Cate Blanchett in Carol (aristocratic, velvety, measured European cadence, crystal-clear enunciation) or Tilda Swinton",
        "scene_staging_reference": "Grand sun-drenched Italian palazzo with polished Carrara marble floor from The Great Beauty, sheer linen curtains billowing in golden hour terrace breeze",
        "why_closest": "Sensory opulence, sculptural sunlight, architectural grace, and timeless high-luxury allure.",
        "narrative_treatment_borrowing": "Proscenium grandeur -> intimate tactile sensory contact -> majestic brand apotheosis.",
        "lighting": "Sculptural chiaroscuro, rich directional golden hour sunlight, deep velvety shadows, specular highlights on glass and metal",
        "palette_and_lut": "Rich cinematic warm gold, deep emerald, and slate black, high dynamic range, delicate film halation",
        "character_archetype": "Sophisticated, statuesque presence, clean sculpted jawline, slow deliberate micro-expressions",
        "locked_wardrobe": "Bespoke tailored dark linen blazer, silk knit top, delicate minimalist jewelry",
        "pillow_shot_motifs": [
            "Golden sunlight slicing across polished Italian marble floor, dust motes floating in silence",
            "Gentle breeze rippling sheer linen curtains in an airy sun-drenched gallery",
            "Water surface ripple in a dark stone basin reflecting arched architectural shadows"
        ],
        "directorial_grammar": "Slow creeping push-in, symmetrical proscenium framing, lingering tactile close-ups",
        "suggested_voiceover_tone": "Sophisticated, velvety, measured European cadence."
    },
    "kinetic_street_energy": {
        "category": "Kinetic Streetwear / Urban Movement / Dynamic Energy",
        "benchmark_film": "Edgar Wright's Baby Driver (2017) / Danny Boyle's Trainspotting (1996) / Nike Kinetic Ad Campaigns",
        "director_dp": "Bill Pope / Anthony Dod Mantle",
        "screenwriter": "Edgar Wright",
        "famous_actor_reference": "Ansel Elgort (Baby) in Edgar Wright's Baby Driver / Ewan McGregor in Trainspotting",
        "voice_actor_reference": "Ansel Elgort in Baby Driver (rhythmic, syncopated, youthful, high-energy confidence) or Tom Holland",
        "scene_staging_reference": "Sunlit Atlanta downtown intersection and retro record store from Baby Driver, wet crosswalk asphalt reflecting neon signs",
        "why_closest": "Rhythmic cutting in lockstep with musical beats, rapid momentum, and dynamic urban athleticism.",
        "narrative_treatment_borrowing": "Sudden burst of movement -> obstacle navigation in rhythm -> triumphant physical finish line.",
        "lighting": "Punchy urban daylight, vibrant street neon, high-energy specular bounce from concrete and glass",
        "palette_and_lut": "High-contrast, punchy saturated primaries, crisp digital sharpness",
        "character_archetype": "Energetic urban mover / runner / skater, athletic stride, dynamic eye contact",
        "locked_wardrobe": "Technical windbreaker, street sneakers, utilitarian crossbody strap",
        "pillow_shot_motifs": [
            "Overhead subway turnstile mechanical counter spinning under fluorescent light",
            "Skateboard wheels rolling over tactile pavement yellow bumps in slow motion",
            "Puddle splash freezing in mid-air reflecting passing city traffic"
        ],
        "directorial_grammar": "Snappy whip pans, low-angle tracking follow shots, rapid rhythmic match cuts",
        "suggested_voiceover_tone": "Punchy, syncopated, high-energy, motivational."
    },
    "mobility_hardware_journey": {
        "category": "Precision Mobility / Kinetic Automotive / Night Driver Flow",
        "benchmark_film": "Nicolas Winding Refn's Drive (2011) / James Mangold's Ford v Ferrari (2019) / Audi Avant Commercials",
        "director_dp": "Nicolas Winding Refn / Newton Thomas Sigel / Phedon Papamichael",
        "screenwriter": "Hossein Amini",
        "famous_actor_reference": "Ryan Gosling (The Driver) in Nicolas Winding Refn's Drive / Christian Bale in Ford v Ferrari",
        "voice_actor_reference": "Ryan Gosling in Drive (calm, low-pitched purr, effortless masculine authority) or Matthew McConaughey in Lincoln commercials",
        "scene_staging_reference": "Empty concrete storm drain and twilight Los Angeles coastal highway from Drive, leather-wrapped steering wheel and dashboard glow",
        "why_closest": "Hypnotic night driving, precision mechanical craft, reflections gliding across curves, and effortless control.",
        "narrative_treatment_borrowing": "Ignition / engine purr -> kinetic navigation through dusk neon highway -> scenic stillness overlooking horizon.",
        "lighting": "Low-angle dashboard amber glow, overhead sodium highway lights slicing rhythmically across windshield, metallic specular reflections",
        "palette_and_lut": "Cyan and deep amber sodium contrast, rich blacks, metallic gleam, Kodak 2383 LUT",
        "character_archetype": "Calm, focused driver with steady hands on steering wheel, observant side profile, quiet mastery",
        "locked_wardrobe": "Minimalist dark leather driving jacket, dark henley shirt, analog chronograph watch",
        "pillow_shot_motifs": [
            "Overhead camera of headlights carving two sharp beams of light through dark canyon road",
            "Slow motion close-up of water droplets beading and streaming off aerodynamic curved hood",
            "Dashboard needles sweeping smoothly across glowing mechanical gauges"
        ],
        "directorial_grammar": "Hood-mounted low angle, tracking side-by-side with wheels, slow push-in on rearview mirror gaze",
        "suggested_voiceover_tone": "Deep, purring, understated confidence, calm mechanical authority."
    },
    "everyday_realism_contemplative": {
        "category": "Contemplative Realism / Everyday Life / Artisanal Resilience",
        "benchmark_film": "Yasujirō Ozu's Tokyo Story (1953) / Edward Yang's Yi Yi (2000)",
        "director_dp": "Yasujirō Ozu / Edward Yang / Yuh-wei Peng",
        "screenwriter": "Kōgo Noda / Yasujirō Ozu",
        "famous_actor_reference": "Chishū Ryū in Yasujirō Ozu's Tokyo Story / Wu Nien-jen in Edward Yang's Yi Yi",
        "voice_actor_reference": "Morgan Freeman in The Shawshank Redemption (warm, honest, paternal, gentle everyday wisdom) or Chishū Ryū",
        "scene_staging_reference": "Quiet sunlit wooden hallway and tatami living room from Tokyo Story, sliding wooden shoji doors, shoes neatly aligned at threshold",
        "why_closest": "Grounded domestic truth, authentic human relationships, and subtle emotional nuance.",
        "narrative_treatment_borrowing": "Everyday threshold arrival -> gentle domestic observation -> unforced family bonding or realization.",
        "lighting": "Natural daylight through windows, soft domestic ambient glow, balanced midtones, zero artificial glare",
        "palette_and_lut": "Natural film tones, authentic skin subsurface scattering, rich earth tones, organic tonal rolloff",
        "character_archetype": "Grounded, authentic everyday person, natural relaxed posture, gentle contemplative micro-expressions, unforced demeanor",
        "locked_wardrobe": "Clean minimalist cotton shirt, linen trousers, simple canvas sneakers, subtle everyday watch",
        "pillow_shot_motifs": [
            "Ozu-style low-angle tatami shot of a quiet sunlit wooden hallway with shoes neatly aligned at threshold",
            "Ceramic teapot on low wooden table with gentle rising steam against paper screen",
            "Fresh laundry fluttering softly on balcony railing in gentle afternoon breeze",
            "Potted plant leaves trembling slightly under soft morning window rain"
        ],
        "directorial_grammar": "Locked-off low-angle tatami shots, unhurried cutting rhythm, lingering atmospheric pauses, graphic match cuts",
        "suggested_voiceover_tone": "Honest, warm, understated, gentle everyday reflection."
    },
    "quirky_indie_pastel": {
        "category": "Quirky Indie / Whimsical Symmetrical Comedy",
        "benchmark_film": "Wes Anderson's The Grand Budapest Hotel (2014) / Moonrise Kingdom (2012)",
        "director_dp": "Wes Anderson / Robert Yeoman",
        "screenwriter": "Wes Anderson / Hugo Guinness",
        "famous_actor_reference": "Ralph Fiennes (M. Gustave) and Tony Revolori in Wes Anderson's The Grand Budapest Hotel",
        "voice_actor_reference": "Ralph Fiennes in The Grand Budapest Hotel (rapid, impeccably articulated, witty, theatrical cadence) or Alec Baldwin (Royal Tenenbaums narrator)",
        "scene_staging_reference": "Perfect pastel pink lobby and symmetrical elevator of The Grand Budapest Hotel, brass concierge desk, red carpet runner",
        "why_closest": "Strict planimetric symmetry, saturated pastel palette, deadpan comedic timing, and meticulous props.",
        "narrative_treatment_borrowing": "Symmetrical tableau -> eccentric procedural interaction -> dry comedic payoff.",
        "lighting": "Flat, vibrant pastel illumination, crisp retro 1970s warm fill, shadowless theatrical clarity",
        "palette_and_lut": "35mm Fuji saturated mustard yellow, pastel pink, and powder blue palette, vintage warm grading",
        "character_archetype": "Eccentric, precise posture, deadpan comedic expression, symmetrical grooming, expressive eyes",
        "locked_wardrobe": "Tailored mustard corduroy suit jacket, cream knit vest, velvet bowtie, vintage tortoiseshell spectacles",
        "pillow_shot_motifs": [
            "Perfectly centered still life on vintage pastel tablecloth with porcelain teacup and brass compass",
            "Symmetrical row of neatly arranged retro leather-bound books on a mint-green shelf",
            "Static frontal view of closed pastel elevator doors with glowing brass floor indicator"
        ],
        "directorial_grammar": "Strict planimetric 1-point perspective, 90° whip pans, centered symmetrical framing, deadpan pauses",
        "suggested_voiceover_tone": "Crisp, enunciated, witty, storybook narrator cadence."
    },
    "thriller_tension_heist": {
        "category": "High-Stakes Thriller / Modern Heist / Kinetic Urban",
        "benchmark_film": "Michael Mann's Heat (1995) / Christopher Nolan's The Dark Knight (2008)",
        "director_dp": "Michael Mann / Christopher Nolan / Wally Pfister / Dante Spinotti",
        "screenwriter": "Michael Mann / Jonathan Nolan",
        "famous_actor_reference": "Al Pacino / Robert De Niro in Michael Mann's Heat / Christian Bale in Nolan's The Dark Knight",
        "voice_actor_reference": "Christian Bale in The Dark Knight / Robert De Niro in Heat (taut, raspy, urgent, razor-sharp focus)",
        "scene_staging_reference": "Sleek glass bank vault corridor and blue-lit highway interchange from Heat, polished concrete floors reflecting cool overhead fluorescent lights",
        "why_closest": "Precision urban tension, anamorphic steel-blue palette, high stakes, and relentless momentum.",
        "narrative_treatment_borrowing": "Tense countdown -> high-stakes physical execution -> narrow escape into urban shadow.",
        "lighting": "Cool steel-blue urban night, harsh fluorescent glare, headlights slicing through darkness, sodium-vapor reflections",
        "palette_and_lut": "High-contrast 35mm anamorphic, deep blacks, sharp metallic highlights, steel blue and tungsten contrast",
        "character_archetype": "Intense, disciplined professional, sharp gaze, measured athletic movement, sharp jawline",
        "locked_wardrobe": "Dark charcoal tailored suit, pressed dark shirt, minimalist leather shoes, matte black wristwatch",
        "pillow_shot_motifs": [
            "City highway traffic light streaks filmed from an elevated overpass at midnight",
            "Blinking green and red server rack LED lights reflecting in polished server room floor",
            "Surveillance camera lens slowly rotating against wet concrete wall"
        ],
        "directorial_grammar": "Lateral tracking shot parallel to stride, dynamic J-cut/L-cut transitions, tight telephoto isolation",
        "suggested_voiceover_tone": "Tense, low-pitched, urgent, tight focus."
    },
    "anime_cinematic_fantasy": {
        "category": "High-Fidelity 2D Anime / Dramatic Fantasy & Action",
        "benchmark_film": "Demon Slayer: Kimetsu no Yaiba (ufotable, 2019) / Frieren: Beyond Journey's End (Madhouse, 2023)",
        "director_dp": "Haruo Sotozaki / Keiichiro Saito / Yuichi Terao",
        "screenwriter": "Koyoharu Gotouge / Kanehito Yamada",
        "famous_actor_reference": "stylized 2D anime character design with expressive dark ink outlines, clean facial proportions, and sharp silhouette framing",
        "voice_actor_reference": "Natsuki Hanae / Atsumi Tanezaki (earnest, restrained emotion rising cleanly under grief and resolve)",
        "scene_staging_reference": "Ashen stone ruins beneath a diffused overcast sky, clear foreground-midground-background silhouettes and wind-driven debris layers",
        "why_closest": "Maintains unified 2D Japanese cel-shaded animation craft, consistent dark ink linework, painterly backgrounds, and emotional restraint.",
        "narrative_treatment_borrowing": "Quiet aftermath and shared grief -> rising ember tension -> kinetic sacrifice and gentle dawn closure.",
        "lighting": "Overcast cool slate key light contrasted with crisp golden-amber fire rim highlights, subtle volumetric haze",
        "palette_and_lut": "High-fidelity 2D Japanese anime cinematography, muted ash-grey and slate-blue palette punctuated by warm ember amber, consistent two-tone cel shading",
        "character_archetype": "Expressive 2D anime character aesthetic with uniform crisp dark ink lineart, clean two-tone cel shading, and faithful hair/garment silhouette",
        "locked_wardrobe": "Consistent anime costume design and torn cloth silhouettes repeated verbatim across every cut",
        "pillow_shot_motifs": [
            "Drifting grey ash flakes settling onto cracked charcoal stone in quiet overcast 2D anime art",
            "Ripped fabric ribbon fluttering slowly against soot-stained ruins under pale wind",
            "Warm dying lantern embers flickering against damp painted slate stones"
        ],
        "directorial_grammar": "Classic anime staging: 90-degree pure side profiles, dramatic stillness before burst sakuga motion, clean silhouetted action cuts",
        "suggested_voiceover_tone": "Intimate, composed anime monologue cadence with quiet resolve."
    }
}


def discover_closest_benchmark_work(
    idea_text: str,
    kind: str = "short_film",
    product_category: str = "general_lifestyle",
    modelscope_client: Any = None,
    style_tags: list[str] | None = None,
    style: str = "",
) -> dict[str, Any]:
    """Uses online search and ModelScope cinematic reasoning to find the closest mature film or script benchmark."""
    from .prompt_compiler import prompt_compiler

    style_profile = prompt_compiler.resolve_brief_style(
        {"text": idea_text, "kind": kind, "style": style, "style_tags": style_tags or []}
    )
    is_animation_project = bool(style_profile["is_animation"])

    if not idea_text or not idea_text.strip():
        default_key = "anime_cinematic_fantasy" if is_animation_project else "everyday_realism_contemplative"
        matched = CINEMATIC_BENCHMARKS[default_key]
        return {
            "grounded": True,
            "category_key": default_key,
            "benchmark": matched,
            "source": "curated_fallback"
        }

    # Attempt dynamic LLM discovery if ModelScope is available
    if modelscope_client and modelscope_client.is_configured():
        try:
            client, key = modelscope_client.pool.acquire_client()
            vision_model = config.get("modelscope_model", "Qwen/Qwen3.8-Flash-Next")

            if is_animation_project:
                medium_requirement = (
                    "CRITICAL ANIMATION / ANIME REQUIREMENT: This project explicitly uses an ANIMATED / ANIME visual medium "
                    f"({style_profile['explicit_style'] or '2D Anime'}).\n"
                    "You MUST select ONE acclaimed animated/anime film, series, or studio masterwork matching the story's tone "
                    "(e.g., Demon Slayer / ufotable, Frieren: Beyond Journey's End / Madhouse, Violet Evergarden / Kyoto Animation, "
                    "Attack on Titan, Princess Mononoke, or Spider-Verse ONLY if stylized 3D is asked).\n"
                    "DO NOT choose live-action films (like Mad Max, Blade Runner, Heat, or Children of Men), DO NOT cite live-action film stocks "
                    "(NO Kodak 2383, NO 35mm film grain, NO live-action actors like Tom Hardy or Saoirse Ronan), and lock ONE unified "
                    "animation studio look (lineart weight, cel-shading style, palette) across the whole benchmark."
                )
            else:
                medium_requirement = (
                    "CRITICAL LIVE-ACTION REQUIREMENT: For all live-action productions (the standard and default, unless format/style explicitly requests anime/animation/cartoon), "
                    "you MUST identify an acclaimed LIVE-ACTION feature film, award-winning live-action commercial, or screenplay "
                    "(e.g. Hirokazu Kore-eda's Our Little Sister / Still Walking, Shunji Iwai's Love Letter / April Story, Edward Yang's Yi Yi, Wim Wenders' Perfect Days, Tom Tykwer's Run Lola Run, Akira Kurosawa, After the Rain).\n"
                    "STRICTLY FORBID selecting 2D anime, animated films, or cartoon works (e.g. Spirited Away, Your Name, Suzume, Ghibli, Makoto Shinkai). "
                    "All character archetypes, famous actors, and voice actors MUST be real-world live-action human actors (e.g. Suzu Hirose, Nana Komatsu, Koji Yakusho), "
                    "NEVER anime characters (e.g. Mitsuha, Chihiro, Suzume). Selecting anime titles contaminates diffusion video models and causes medium collapse into 2D illustrations."
                )

            system_prompt = (
                "You are an acclaimed film director and commercial creative archivist.\n"
                "Given the user's project idea, format, visual style, and category, identify the single closest acclaimed film, "
                "series, famous award-winning commercial campaign, or celebrated screenplay that best matches this concept, "
                "narrative arc, emotional rhythm, and aesthetic world.\n\n"
                f"{medium_requirement}\n\n"
                "Your response MUST be valid JSON with this exact schema:\n"
                "{\n"
                "  \"benchmark_film\": \"Title (Year) / Key Reference\",\n"
                "  \"director_dp\": \"Director / Studio / Cinematographer\",\n"
                "  \"screenwriter\": \"Screenwriter / Creative Agency\",\n"
                "  \"famous_actor_reference\": \"Character visual/acting archetype matching the chosen medium\",\n"
                "  \"voice_actor_reference\": \"Voice actor vocal archetype and delivery timbre (e.g. Natsuki Hanae / Atsumi Tanezaki for anime, Scarlett Johansson / Koji Yakusho for live-action)\",\n"
                "  \"scene_staging_reference\": \"Exact iconic scene location, spatial blueprint, and architectural staging\",\n"
                "  \"category\": \"Genre & Aesthetic Category\",\n"
                "  \"why_closest\": \"2-3 sentences explaining exactly why this work is the closest benchmark\",\n"
                "  \"narrative_treatment_borrowing\": \"How the narrative structure, conflict, and beats should be adaptively borrowed\",\n"
                "  \"lighting\": \"Motivated light sources, color temperature, and shadows\",\n"
                "  \"palette_and_lut\": \"Single locked visual medium & color harmony (NO live-action Kodak film stock for anime; exact unified cel/lineart look for anime)\",\n"
                "  \"character_archetype\": \"Consistent character archetype description matching the medium\",\n"
                "  \"locked_wardrobe\": \"Invariant wardrobe tokens repeated across all shots\",\n"
                "  \"pillow_shot_motifs\": [\"3-4 diegetic atmospheric empty cutaways strictly matching this specific world\"],\n"
                "  \"directorial_grammar\": \"Lens focal lengths / anime framing grammar, 90° pure side profile, motivated moves\",\n"
                "  \"suggested_voiceover_tone\": \"Vocal cadence and acoustic tone for voice-over narration\"\n"
                "}"
            )

            user_prompt = (
                f"Creative Project Concept:\n"
                f"- Concept Text: {idea_text}\n"
                f"- Declared Format: {kind}\n"
                f"- Explicit Visual Medium & Style: {style_profile['canonical_style']}\n"
                f"- Style Tags: {', '.join(style_profile['style_tags']) or 'None'}\n"
                f"- Product Category: {product_category}\n"
                f"Requirement: Strictly honor the visual medium ({style_profile['medium'].upper()}). "
                f"Find the closest benchmark work, adapt its 4-pillar visual bible, and output valid JSON."
            )

            resp = client.chat.completions.create(
                model=vision_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.3,
                max_tokens=1400
            )
            raw_text = resp.choices[0].message.content or ""
            m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw_text)
            clean_json = m.group(1) if m else raw_text.strip()
            data = json.loads(clean_json)

            if data.get("benchmark_film") and data.get("character_archetype"):
                # Enrich with Wikipedia search for the benchmark film title
                film_title = data.get("benchmark_film", "").split("(")[0].strip()
                wiki_info = query_wikipedia(film_title + " film")
                if not wiki_info:
                    wiki_info = query_wikipedia(film_title)

                if wiki_info:
                    data["wikipedia_reference"] = {
                        "title": wiki_info.get("title"),
                        "summary": wiki_info.get("summary")[:300]
                    }

                logger.info(f"Dynamically discovered closest benchmark work: {data.get('benchmark_film')}")
                return {
                    "grounded": True,
                    "category_key": "dynamic_online_discovery",
                    "benchmark": data,
                    "source": "online_llm_discovery"
                }
        except Exception as e:
            logger.warning(f"Dynamic benchmark discovery encountered error ({e}); falling back to curated library.")

    # Curated library fallback with intelligent semantic scoring
    text_lower = idea_text.lower()
    key = "anime_cinematic_fantasy" if is_animation_project else "everyday_realism_contemplative"

    if is_animation_project:
        key = "anime_cinematic_fantasy"
    elif any(w in text_lower for w in ["wong kar-wai", "wong kar wai", "in the mood for love", "chungking", "romance", "romantic", "melancholy", "nostalg", "heartbreak", "subway", "王家卫", "花样年华", "重庆森林", "思念", "雨夜", "独白", "怀旧", "失恋"]):
        key = "urban_romance_melancholy"
    elif any(w in text_lower for w in ["fincher", "zodiac", "seven", "detective", "police", "investigat", "crime", "mystery", "clue", "code", "hacker", "late night office", "archive", "侦探", "悬疑", "破案", "档案", "黑客", "警探"]):
        key = "noir_detective"
    elif product_category == "wearable_tech" or any(w in text_lower for w in ["smart-glass", "smart glass", "smartglass", "smart-watch", "smartwatch", "wearable", "gadget", "科技感", "智能眼镜", "智能穿戴", "数码产品", "高科技"]) or re.search(r"\b(smart|glasses|hud|wearable)\b", text_lower):
        key = "sleek_tech_minimalism"
    elif product_category == "packaged_consumable" or any(w in text_lower for w in ["tea", "teapot", "ritual", "mindful", "茶", "茶水", "茶叶", "陶艺"]) or (any(w in text_lower for w in ["coffee", "wine", "drink", "cup", "pouch", "bottle", "perfume", "fragrance", "咖啡", "酒", "饮料", "香水"]) and (re.search(r"\b(?:ad|ads|commercial|spot|brand|product)\b", text_lower) or any(w in text_lower for w in ["广告", "产品", "冲泡", "品尝"]))):
        key = "sensory_tea_and_craft"
    elif product_category == "mobility_hardware" or re.search(r"\b(car|cars|drive|driving|auto|vehicle|speed|highway)\b", text_lower) or any(w in text_lower for w in ["车", "汽车", "驾驶", "公路"]):
        key = "mobility_hardware_journey"
    elif any(w in text_lower for w in ["luxury", "fashion", "perfume", "fragrance", "jewelry", "jewel", "couture", "elegance", "chanel", "dior", "奢侈品", "香水", "美妆", "珠宝", "高级感", "名表", "时尚"]):
        key = "luxury_commercial_elegance"
    elif any(w in text_lower for w in ["street", "sport", "running", "run", "sneaker", "skate", "skateboard", "kinetic", "beat", "潮流", "运动", "街头", "滑板", "跑步", "球鞋"]):
        key = "kinetic_street_energy"
    elif any(w in text_lower for w in ["villeneuve", "blade runner", "cyberpunk", "sci-fi", "scifi", "future", "dystop", "dune", "monumental", "brutalist", "space", "赛博", "科幻", "未来", "银翼杀手", "巨构", "废土"]):
        key = "scifi_cyberpunk_brutalist"
    elif any(w in text_lower for w in ["wes anderson", "anderson", "grand budapest", "pastel", "quirky", "whimsical", "symmetry", "hotel", "comedy", "funny", "韦斯安德森", "布达佩斯大饭店", "对称", "复古", "马卡龙"]):
        key = "quirky_indie_pastel"
    elif any(w in text_lower for w in ["heat", "nolan", "thriller", "heist", "action", "chase", "gun", "conspiracy", "escape", "fight", "诺兰", "追逐", "枪战", "抢劫", "特工", "谍战", "动作"]):
        key = "thriller_tension_heist"
    elif re.search(r"\b(?:ad|ads|commercial|spot|brand)\b", text_lower) and not any(w in text_lower for w in ["tea", "茶"]):
        key = "sleek_tech_minimalism"

    matched = CINEMATIC_BENCHMARKS.get(key, CINEMATIC_BENCHMARKS["everyday_realism_contemplative"])

    # Online enrichment if a specific film was explicitly mentioned
    online_enrichment = None
    film_match = re.search(r"(?:style\s+of|like|in\s+the\s+style\s+of|inspired\s+by)\s+([A-Za-z0-9\s'’-]{3,30})", idea_text, re.IGNORECASE)
    if film_match:
        potential_film = film_match.group(1).strip()
        online_enrichment = query_wikipedia(potential_film + " film")

    return {
        "grounded": True,
        "category_key": key,
        "benchmark": matched,
        "online_enrichment": online_enrichment,
        "source": "curated_semantic_match"
    }


def search_cinematic_benchmark(
    idea_text: str,
    kind: str = "short_film",
    product_category: str = "general_lifestyle",
    modelscope_client: Any = None,
    style_tags: list[str] | None = None,
    style: str = "",
) -> dict[str, Any]:
    """Analyzes the user's idea, searches online for the closest benchmark film/script, and builds the visual bible."""
    result = discover_closest_benchmark_work(
        idea_text=idea_text,
        kind=kind,
        product_category=product_category,
        modelscope_client=modelscope_client,
        style_tags=style_tags,
        style=style,
    )
    matched = result.get("benchmark", {})
    key = result.get("category_key", "custom")

    pillow_bullets = "\n".join(f"    * {m}" for m in matched.get("pillow_shot_motifs", []))
    cinematic_summary = (
        f"• Benchmark Film Reference: {matched.get('benchmark_film')}\n"
        f"• Direction & Cinematography: {matched.get('director_dp')}\n"
        f"• Screenwriter / Dramatic Origin: {matched.get('screenwriter', 'Directorial Master')}\n"
        f"• Famous Actor Reference: {matched.get('famous_actor_reference', 'Iconic film performance')}\n"
        f"• Famous Voice Actor Reference: {matched.get('voice_actor_reference', 'Warm, resonant delivery')}\n"
        f"• Scene Staging & Architecture Reference: {matched.get('scene_staging_reference', 'Iconic architectural layout')}\n"
        f"• Why Closest Benchmark: {matched.get('why_closest', 'Closely embodies the emotional arc and visual grammar.')}\n"
        f"• Adaptive Narrative Treatment: {matched.get('narrative_treatment_borrowing', 'Structured causal progression from friction to release.')}\n"
        f"• Lighting Architecture: {matched.get('lighting')}\n"
        f"• Color Palette & Film Print: {matched.get('palette_and_lut')}\n"
        f"• Character Archetype Anchor: {matched.get('character_archetype')}\n"
        f"• Invariant Wardrobe Lock: {matched.get('locked_wardrobe')}\n"
        f"• Directorial Grammar: {matched.get('directorial_grammar')}\n"
        f"• Suggested Voiceover Tone: {matched.get('suggested_voiceover_tone', 'Warm, measured, authentic.')}\n"
        f"• Yasujirō Ozu Pillow Shot Motifs (Atmospheric Non-Human Cutaways):\n"
        f"{pillow_bullets}"
    )

    if result.get("online_enrichment"):
        oe = result["online_enrichment"]
        cinematic_summary += f"\n• Online Stylistic Note ({oe.get('title')}): {oe.get('summary', '')[:200]}..."
    elif matched.get("wikipedia_reference"):
        wr = matched["wikipedia_reference"]
        cinematic_summary += f"\n• Wikipedia Reference ({wr.get('title')}): {wr.get('summary', '')[:200]}..."

    return {
        "grounded": True,
        "category_key": key,
        "benchmark": matched,
        "cinematic_summary": cinematic_summary,
        "source": result.get("source", "curated")
    }


# Convenience alias matching legacy imports
search_cinematic_references = search_cinematic_benchmark
