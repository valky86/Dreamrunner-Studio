# 共同硬约束与全域锚定规范：无 ref_image 时的零参考锚定规则 (zero_reference_rule.md)

> [!IMPORTANT]
> **全片统一参考点与美学规范 (Global Invariant Reference Point & Style Standards)**  
> 无论是商业广告 (`ad`)、叙事短片 (`short_film`)、音乐视频 (`music_video`)、电影预告 (`trailer`) 还是故事绘本 (`story`)，在没有用户提供 `ref_image` 的零参考状态下，**全片所有镜头中出现的关键信息（角色、画风、场景、声音、配音、道具、运镜、时序）必须拥有严格明确、跨镜头 100% 统一的硬参考点 (Anchor)**。
> 严禁不同镜头使用不同参考点，严禁中间镜头脱落参考点，严禁使用模糊形容词，严禁画风与介质漂移。

---

## 1. 规范背景与核心问题诊断

在多段视频生成流水线中，如果未提供参考图且未在提示词中严格锁定唯一的硬参考点，扩散模型与多模态生成引擎在跨镜头采样时会发生随机漂移（Entropy Drift）：
- **声音漂移 (Voiceover Drift)**：在镜头 1 中配音为青年女声，在镜头 2 中漂移为成熟低沉女声或完全随机的声线。**根本原因：各镜头的 voiceover 提示词没有绑定同一个著名配音演员/原型（Famous Voice Actor Reference），或者在后续分镜中丢失了该锚点。**
- **风格与介质漂移 (Visual Style & Medium Drift)**：前一镜头是 35mm 胶片实拍质感，后一镜头坍塌为动漫插画或 3D CGI。**根本原因：缺少对标影片的统一美学风格库（Style Bible）和统一胶片 LUT 介质头。**
- **角色骨相与服装漂移 (Character & Wardrobe Drift)**：同一角色在不同分镜中五官骨相变形，或者服装在黑夹克与米色大衣之间切换。
- **场景空间翻转 (Scene Coordinate Flip)**：同一室内场景在不同镜头中 180° 轴线翻转、门窗方位错乱。
- **运动矢量与视线断裂 (Eyeline & Motion Vector Reversal)**：前一镜头向右奔跑，后一镜头突然向左跑；视线对视角度断裂。
- **环境状态失忆 (Environmental Amnesia)**：前镜大雨湿透，后镜衣服瞬间变干；前镜黄昏，后镜突然跳变中午。
- **道具形态变形 (Special Prop Warping)**：核心道具从具体工业型号变为抽象概念，外观每镜一变。
- **声音混入背景音乐 (Soundscape Hallucination)**：在环境音中使用了“音乐”字眼，导致视频模型生成劣质合成音轨。

---

## 2. 全域零参考锚定标准体系 (The Core Pillars)

所有分镜必须严格遵循以下维度的零参考硬锚定标准：

### 2.1 角色锚定 (Characters: Bone Structure & Wardrobe Invariance)
1. **骨相与原型锚定 (Likeness Anchor)**:
   - 每个无参考图的人物，在每次出场的提示词中必须在同一句内同时包含人物名称与专名原型：
     `reminiscent of <Famous Actor> in <Famous Film>` 或 `looks like <Famous Actor> in <Famous Film>`
   - 严禁全片漂移：全片所有镜头针对该角色必须**逐字复用同一个演员与影片原型**。
   - 严禁纯形容词：严禁仅使用 *"a stylish young woman"*、*"handsome man"* 等模糊词汇。
2. **服装词元逐字复用 (Wardrobe Invariant Tokens)**:
   - 提取固定「颜色 + 服装」词元（例如 `charcoal blazer`、`white cotton shirt`、`black leather jacket`），并在所有出场镜头的 `subject_definitions` 与 `detailed_description` 中逐字复用。
   - 严禁跨镜头无故换装（除剧本显式声明的时间跨越 `[Time Jump]` 外）。
3. **物理卡槽绑定 (Permanent Slot Binding)**:
   - 多角色场景下严格分配 `<Subject 1>` 与 `<Subject 2>`，并分别绑定独立锚点。
4. **远景面部防崩保护 (Distance-Aware Facial Protection)**:
   - 远景/全景（24mm/35mm）禁止正脸大特写，采用后随跟拍、侧身剪影或环境烘托，提示词显式声明面部细节柔化；微表情与骨相特写保留给 85mm-135mm 侧特写。

---

### 2.2 视觉风格与美学锚定 (Visual Style & Aesthetic Benchmark Invariance)
> [!IMPORTANT]
> **画风与美学必须锁定到具体的对标影片与物理胶片规格！**
> 杜绝空洞抽象的“电影感”，用工业级参数建立统一的视觉圣经 (Visual Style Bible)。

1. **统一实拍介质声明头 (Unified Medium Header)**:
   - 实拍项目（Live-action）的每一个分镜 prompt 开头必须严格包含：
     ```text
     Live-action, photorealistic 35mm film cinematography, authentic human skin texture, Kodak 2383 35mm film print LUT, practical cinematic lighting, 16:9 frame.
     ```
2. **基准影片美学风格借用 (Benchmark Film Borrowing)**:
   - 必须通过对标影片（Benchmark Film）锁定核心美学语汇（例如：《银翼杀手2049》的赛博朋克清冷高对比、是枝裕和《海街日记》的生活流自然采光与绿意、王家卫《花样年华》的暖色复古旗袍色调、岩井俊二《情书》的清冷蓝调雪景）。全片分镜必须共享同一套美学氛围。
3. **实拍片彻底阻断二次元动漫词元污染 (Anti-Animatic Contamination Standard)**:
   - 实拍项目（Live-Action）严禁引用任何动画片/二次元角色（如《千与千寻》、《你的名字》、《天气之子》、《铃芽之旅》、吉卜力、新海诚）。
   - 严禁使用 `cel-green`, `cel`, `anime` 等动画制作术语。
   - 一旦引入动漫专名，扩散模型在中远景与全景中会由于缺乏特写毛孔约束而直接坍缩为 2D 漫画插画！必须严格引用真实真人电影与真人演员（如是枝裕和《海街日记》广濑铃、岩井俊二《情书》《四月物语》、小松菜奈《恋如雨止》）。
4. **胶片规格、LUT 调色与质感 (Film Stock, LUT & Grain)**:
   - 明确胶片型号与打印 LUT（标准锁定：`Kodak 2383 35mm film print LUT`）。
   - 规定自然的高光微晕（Halation）、平滑的阴影衰减（Rich Shadow Rolloff）、细腻的 35mm 真实胶片微粒（Fine Film Grain），彻底消除数码塑料感和过度锐化。
5. **镜头光学与散景风格 (Optical Lens Signature & Bokeh Profile)**:
   - 明确镜头光学特性：85mm–135mm 定焦远摄压缩、自然奶油般柔和的圆形背景虚化（Creamy Circular Bokeh）、真实的景深层次（Shallow Depth of Field）。
5. **色彩调和三元组 (Color Palette & Harmony Triad)**:
   - 全片确立 2-3 个核心主导色调（如：朱砂红 + 湿润暗青石阶 + 黎明冷灰水雾；或 琥珀暖黄 + 深墨黑）。所有镜头的色调必须在同一色彩空间内有机流动。
6. **物理光源与实际光效 (Practical Lighting Continuity)**:
   - 光源必须具备真实物理动机（如：窗棂穿透的清晨自然逆光、暖调台灯局部照明、湿街霓虹泛光），全片保持光影逻辑与色温一致。
7. **环境介质与丁达尔效应 (Volumetric Atmosphere)**:
   - 描摹空气中的环境介质：微尘光束、薄雾、晨气水汽、雨滴溅射光环。
8. **反动漫/卡通/CGI 防崩护栏 (Anti-Animatic Guard)**:
   - 严禁出现 `anime`、`cartoon`、`animated`、`illustration`、`3D CGI`、`render` 等词汇。
   - 严格禁止单独使用 `"Stylized"`，因为扩散模型读到 `"Stylized"` 会直接坍塌为 3D 卡通渲染。

---

### 2.3 场景与空间坐标锚定 (Scenes: Canonical Spatial Coordinates & 180° Axis)
1. **空间坐标基准表 (Canonical Spatial Coordinate Blueprint)**:
   - 在首次进入核心场景前确立基准坐标：屏幕左侧（Screen-Left）、屏幕右侧（Screen-Right）、中心背景（Center-Background）、前景阻挡物（Foreground Obstruction）。
2. **180° 摄影轴线锁定 (180-Degree Camera Axis Lock)**:
   - 摄像机必须严格固定在轴线单侧（例如严格保持在轴线南侧），连续镜头必须声明相对相机角度偏移：
     ```text
     Same room as previous shot. Camera pans 35° right from the previous subject, keeping the doorframe blurred in the right foreground to maintain spatial anchoring.
     ```
   - 严禁轴线跳跃与无动机镜像翻转。

---

### 2.4 声音与音效锚定 (Sounds: Pure Diegetic Soundscape & Zero Music Leak)
1. **纯自然声效 (Pure Diegetic Foley Only)**:
   - `overall_soundscape:` 字段内必须**仅描述具体的物理声学细节**（脚步踏在湿石上的触感、衣料摩擦、呼吸声、环境底噪、雨滴与风声）。
2. **背景音乐词元绝对抑制 (BGM Suppression Protocol)**:
   - 每个视频镜头的 `non_diegetic_music:` 必须严格声明为 `N/A`（配乐由后期音轨流水线在 timeline 上合成混音）。
   - 严禁在 `overall_soundscape:` 中写入单词 `"music"` 或短语 `"free of background music"`，因为扩散音频注意力层会提取 `"music"` 词元并脑补劣质电音。

---

### 2.5 声音与旁白锚定 (Voices: Mandatory Invariant Voice Reference Point)
> [!CAUTION]
> **旁白必须全片绑定同一个著名配音演员参考点！**
> 这是彻底消除“不同镜头配音音色不一致”的铁律！

1. **唯一著名的配音原型锁定 (Single Invariant Voice Actor Lock)**:
   - 整个成片中，同一个角色的所有旁白与对白，**必须在所有分镜中逐字复用同一个著名配音演员及参考电影名称**！
   - 严禁在 Shot 1 使用演员 A，在 Shot 2 使用演员 B；严禁在后续镜头中将配音原型简化或省略为普通形容词（如 `"in a calm voice"`）。
2. **官方 Native MiniMax-H3 语法格式规范**:
   - 必须在 `<d>` 标签**外部**声明声线原型、语速音调与说话动作：
     ```text
     <Subject 1> with vocal timbre and delivery cadence reminiscent of [Same Acclaimed Actor] in [Same Benchmark Film] (S1) says in an off-screen voiceover: <d>[Language] Exact spoken text here.</d> while lips remain completely closed.
     ```
   - 角色未开口说话时的旁白必须附带：`while lips remain completely closed`，防止面部口型融化变形。
3. **`<d>` 标签内部洁净原则 (Anti-Reading Guard)**:
   - `<d>` 标签内部**仅允许**包含语言标记 `[Language]` 和用户指定的台词文本。
   - 严禁在 `<d>` 内部包含任何动作指示、情感括号或旁白音效，严禁扩散语音引擎念出指令。
4. **无台词防读规则**:
   - 若某镜头无台词，必须完全省略 `<d>` 标签与 `(Sx)` 说话人标记，不得写入“本镜无台词”等元指令。

---

### 2.6 特殊道具与工业规格锚定 (Special Props: Model Number Assertions)
1. **具体型号断言 (Exact Model Number Assertions)**:
   - 出现的特殊道具、手机、车辆、精密设备必须声明为具体型号（如 `Aster One Pro, dark grey titanium frame`、`Vintage Leica M3`、`Omega Speedmaster`）。
   - 严格禁止使用比喻句（如 `looks like a sleek modern phone`、`similar to a luxury sports car`），比喻句会诱发模型在每一镜重新设计该物件。
2. **接触证据与微动态 (Micro-Contact Evidence)**:
   - 道具持握描述其接触阴影、边缘反光、衣袖腕部支撑，禁止长篇解剖手指骨节。
3. **商业 Packshot 双界锁定 (Hero Packshot FL2V Clamping)**:
   - 商业广告收尾英雄定妆镜头锁定为 `5.0s`，通过 ComfyUI `workflows/FL2V PIKA H3.json` 进行首尾双帧钳制，确保品牌标志与包装零变形。

---

### 2.7 导演语法与镜头序列规范 (Directorial Grammar & Framing)
1. **高危动作“三镜切分法则” (The 3-Shot Chop)**:
   - 涉及抓取、递物、道具互动的动作，严禁一镜到底，必须切分为三镜头：起手动作中景（~2.5s） $\to$ 接触点微距特写（~1.5s） $\to$ 反打/反应完成镜头（~2.5s）。
2. **小津安二郎“枕词空镜” (Yasujirō Ozu Pillow Shots)**:
   - 4 镜以上的序列必须穿插 1.5s-2.5s 的纯环境空镜（石阶雨滴、晨光水雾、建筑几何），提供视觉呼吸窗口并缓冲模型熵增。
3. **多角度侧切与纪实伪抓拍 (Multi-Angle Side Profiles & Voyeuristic Framing)**:
   - 广泛采用 90° 纯侧脸特写（85mm/100mm）与透过百叶窗/玻璃/人群的伪抓拍，彻底取缔呆板的正脸大头照。

---

### 2.8 运镜动力学与物理运动锚定 (Camera Motion & Kinetic Grammar)
1. **有动机的物理机位运动 (Motivated Physical Camera Motions)**:
   - 相机推拉摇移必须有明确的情感或物理动作驱动，严禁无目的的随机漂浮。
   - 官方推荐运镜语法：
     - **缓慢匀速推进 (Slow Creep-In Push)**：用于加剧心理聚焦与情绪张力（速度控制在 0.3–0.5 m/s）。
     - **横向平行跟拍 (Lateral Tracking Dolly)**：平行于奔跑或行走步态，产生前景自然视差模糊。
     - **180°/360° 环绕弧形运镜 (Orbital Arc)**：展现人物顿悟、空间转变或孤立感。
     - **后随跟拍 (Rear Follow Tracking)**：镜头跟随人物背后，保留空间纵深与消失点。
     - **静止凝视 (Static Tatami Hold)**：低机位完全静止，观察光影、水流与微动态。
2. **禁止非物理飞天穿模 (Anti-Floating Camera Guard)**:
   - 严格禁止无法由真实摄影机/摇臂/滑轨实现的“非物理无人机乱穿”、“空间扭曲缩放”，确保真实光学透视。

---

### 2.9 视线对齐、运动矢量守恒与电影导演180°轴线标准 (Eyeline Match, Motion Vector Invariance & 180° Action Axis)
1. **电影导演 180° 运动轴线绝对锁定 (The 180° Action Axis Lock)**:
   - 在连续运动/奔跑/行进场面中，虚拟运动线两侧划分为“轴线南侧”与“轴线北侧”。摄影机机位**必须严格固定在轴线的一侧（例如：南侧）**。
   - **严禁无故跳轴 (Prohibit Axis Jumps / Reverse Flips)**：镜头切换时，严禁摄影机跳到轴线另一侧，否则角色会突发反向运动，造成视觉严重跳脱。
2. **屏幕运动矢量守恒 (Screen Direction Vector Consistency)**:
   - 角色在全片连续奔跑或行进序列中，**必须维持单向恒定的运动矢量**（标准推荐：自左向右 Screen-Left $\to$ Screen-Right，朝东 90°）。
   - 侧特写机位必须固定拍摄角色的同一侧侧脸（如左脸面向摄影机）。
   - 严禁某一镜头向右跑，下一镜头无故向左跑。
3. **背景视差光流正交规律 (Background Parallax Optical Flow)**:
   - 当角色自左向右奔跑（$\rightarrow$）且摄影机同向跟拍时，背景中静止的环境参照物（鸟居立柱、树木、石灯笼、路面）在摄影机相对视野中**必须自右向左快速后退（$\leftarrow$）**。
   - 严禁在提示词中写反视差（如写出 `pillars strobe past screen-right` 倒置光流指令，这会误导扩散模型将角色判定为向左运动）。
4. **终局停滞/平息体态锚定 (Terminal Settling Stance Lock)**:
   - 在奔跑结束、冲刺完成后的平息/释放镜头中（如第 6 段）：
     - 角色必须固定停靠在**银幕左侧或中央**，身体重心与视线严格保持**朝向银幕右侧（Screen-Right）**，继续保持左侧面轮廓。
     - 摄影机依然保持在轴线南侧，严禁出现 180° 镜像翻转或因远景而幻觉出两个角色的情况。
5. **视线角度匹配 (Eyeline Match)**:
   - 屏幕左侧角色视线固定为向右 15°–20°；反打镜头中的右侧角色视线固定为向左 15°–20°，确保剪辑对视关系成立。

---

### 2.10 时序因果与环境状态累积 (Chronological Environmental States & Weather Continuity)
1. **物理状态持续累积 (State Persistence & Accumulation)**:
   - 物理环境所造成的痕迹在后续镜头必须持续累积（如：前镜淋雨，后镜头发必须湿漉贴额、衣服深色浸湿贴肤、地面保持水洼反射；泥水飞溅必须在鞋面上保留），严禁环境记忆闪退。
2. **时段单调前进法则 (Monotonic Time-of-Day Progression)**:
   - 在单一时间线场面中，光线时间必须严格单调演进（清晨破晓 $\to$ 晨光漫射 $\to$ 正午；或 黄昏金芒 $\to$ 蓝调暮色 $\to$ 夜晚霓虹），严禁同一场景内时间倒流或胡乱跳变。

---

### 2.11 动态排版与字幕美学规范 (Typography & Kinetic Subtitle Standard)
1. **凝练文学排版标语 (Cinematic Title Cards)**:
   - 每个分镜的 `notes` 字段可定义 2–3 词的全大写、高质感文学标语（如 `Title Card: 'FIRST BREATH'`, `'RUN ON.'`, `'KEEP MOVING'`, `'BEYOND THE GATE'`）。
2. **全后期合成与零假字防读 (Zero Hallucinated In-Image Text)**:
   - 严禁在视频生成提示词中要求扩散模型“在画面中画出字幕”，避免产生乱码爬行；所有字体排版由 Captions MCP 或后期合成流水线基于 ASS 矢量样式渲染（支持高雅金色衬线体 `cinematic_gold_serif` 与现代极简无衬线体）。

---

### 2.12 多角色空间距离与站位卡槽 (Multi-Character Spatial Blocking)
1. **物理间距定量描述**:
   - 双人或多人同框时，明确声明两人相对距离（如“相距 1.2 米隔着吧台面对面”、“并排站立在地铁门边，肩距 20cm”）。
2. **左右站位绝对锚定**:
   - `<Subject 1>` 与 `<Subject 2>` 在场面中分别锁定在 180° 轴线的固定侧，防止画面中两人身份融解或脸部混杂。

---

## 3. 策略校验层契约 (`strategy.check_reference_grounding`)

在 `backend/director_plus/energy/strategy.py` 中，策略层通过机器判定规则严格对账并输出报告：

| 校验规则代号 | 检查项 | 严重级别 | 判定机制 |
|---|---|:---:|---|
| `zero_ref_voice_cross_shot_drift` | **全片声音参考点统一性** | **hard** | 提取所有镜头的配音演员原型，若存在多个不同演员原型则立刻报 hard 冲突。 |
| `zero_ref_voice_missing_anchor` | **后续镜头声音原型丢失** | **hard** | 前镜有声明配音演员，后镜有台词但丢失了该演员原型（仅用普通形容词）。 |
| `zero_ref_likeness` | 角色骨相原型声明 | **hard** | 无图人物每镜必须有 `reminiscent of / looks like <专名>`。 |
| `zero_ref_wardrobe` | 服装词元跨镜逐字复用 | **hard** | 同一人物在不同镜头中提取的服装 token 必须多数一致。 |
| `zero_ref_imagery_drift` | 视觉风格与介质统一性 | **hard** | 实拍片每镜必须包含 35mm 实拍头，严禁混入 `anime`/`cartoon`/`cel-green`/动漫专名。 |
| `zero_ref_motion_vector_drift` | 运动矢量与视差光流 | **hard** | 严禁倒置的背景光学视差（向右跑背景向右后退）或镜头间运动方向冲突。 |
| `zero_ref_soundscape_music_leak` | 环境音纯净度 | **hard** | `overall_soundscape` 严禁出现 `"music"` 词元，`non_diegetic_music` 必须为 `N/A`。 |
| `zero_ref_product` | 道具与产品型号断言 | **hard** | 产品禁止比喻（`looks like a...`），必须为型号断言。 |
| `positive_description` | T2VA 正面描述 | **hard** | 严禁出现 `no human face` 等否定短语。 |

---

## 4. 全链路执行保证 (Pipeline Enforcement)

1. **Pass 1 (IntentClassifier)**: 锁定基准影片、唯一配音演员（`famous_voice_actor`）、核心色彩空间与运镜语汇，写入 `narrative_spine` 的每一拍。
2. **Pass 2 (ModelScopeClient.plan_production)**: Storyboard 生成提示词显式注入本规范，强制所有镜头复用该配音演员、视觉介质头与运动矢量。
3. **Pass 2.5 (verify_and_fix_continuity)**: 连续性对账审计全部维度（角色、风格、空间、声效、声音、道具、时序、状态），重写时严禁脱落或替换参考点。
4. **Pass 3 (PromptCompiler & Director Formatting)**: 最终入库前自动对齐 `voice_description`、视觉介质头与环境音，消除任何遗漏。
