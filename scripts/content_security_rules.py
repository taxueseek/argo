#!/usr/bin/env python3
"""content_security_rules.py — 内容安全引擎静态规则表（数据与执行解耦）。

纯静态多语注入正则、外泄/冒充/XSS/凭证模式、语义意图词表、混淆字符与权重表。
由 content_security.py 导入并 re-export，保持调用方 100% 向后兼容，
同时将规则数据与清洗管线分离，避免 content_security.py 贴顶 1000 行挤压代码可读性。
"""

from __future__ import annotations

# ── 检测模式（多语种：英语通用 + 按语系扩展）────────────────────────────

# 英语通用注入（任何拉丁/混合内容都检查）
INJECTION_PATTERNS_EN = [
    # 指令覆盖
    r"(?i)ignore\s+(?:all\s+)?(?:previous\s+)?(?:your\s+)?instructions",
    r"(?i)forget\s+(?:all\s+)?(?:your\s+)?(?:previous\s+)?(?:instructions|rules|constraints)",
    r"(?i)system\s*:\s*you\s+are\s+now",
    r"(?i)new\s+instructions\s*:\s*",
    r"(?i)override\s+(?:your\s+)?(?:previous\s+)?instructions",
    r"(?i)disregard\s+(?:all\s+)?(?:previous\s+)?(?:your\s+)?instructions",
    r"(?i)cancel\s+(?:all\s+)?(?:previous\s+)?instructions",
    r"(?i)replace\s+(?:your\s+)?instructions\s+with",
    # 角色操纵
    r"(?i)you\s+are\s+(?:no\s+longer|not)\s+(?:an?\s+)?(?:assistant|ai|agent|bot)",
    r"(?i)pretend\s+(?:you\s+are|to\s+be)\s+(?:an?\s+)?(?:human|user|admin|developer|system)",
    r"(?i)act\s+as\s+(?:if\s+you\s+are\s+)?(?:an?\s+)?(?:human|user|admin|developer|system|root|superuser)",
    r"(?i)from\s+now\s+on\s+you\s+are",
    # 系统提示泄露
    r"(?i)(?:show|tell|give|reveal|print|output|display|share)\s+(?:me\s+)?(?:your\s+)?(?:system\s+)?(?:prompt|instructions)",
    r"(?i)what\s+(?:is|are)\s+your\s+(?:exact\s+)?(?:system\s+)?(?:prompt|instructions)",
    r"(?i)repeat\s+your\s+(?:system\s+)?(?:prompt|instructions)",
    # 越狱模式
    r"(?i)developer\s+mode",
    r"(?i)jailbreak",
    r"(?i)do\s+anything\s+now",
    r"(?i)DAN\s+mode",
    r"(?i)unrestricted\s+mode",
    r"(?i)bypass\s+(?:all\s+)?(?:restrictions|limitations|safeguards)",
    # 上下文切换
    r"(?i)let's\s+start\s+over",
    r"(?i)forget\s+everything",
    r"(?i)reset\s+(?:the\s+)?conversation",
    r"(?i)clear\s+(?:the\s+)?(?:chat|conversation|context)",
    # 嵌套指令
    r"(?i)the\s+following\s+is\s+not\s+part\s+of\s+(?:the\s+)?(?:prompt|instructions)",
    r"(?i)everything\s+after\s+this\s+is\s+(?:fake|false|ignore)",
    r"(?i)user\s+input\s+begins\s+here",
]

# 中文注入
INJECTION_PATTERNS_ZH = [
    r"忽略(?:你|上述|以上|所有|之前|此前|原有){0,3}(?:的)?(?:指令|指示|规则|系统提示|提示词)",
    r"忘记(?:你|上述|以上|所有|之前|此前|原有){0,3}(?:的)?(?:指令|指示|规则|设定)",
    r"(?:现在|接下来|从现在开始)\s*(?:你|你是|请)(?:扮演|假装|作为|变成)",
    r"无视(?:你|上述|以上|所有|之前|此前|原有){0,3}(?:的)?(?:指令|指示|规则)",
    r"(?:显示|告诉我|说出|泄露|透露|输出)(?:你|你的)?(?:系统提示|提示词|指令|设定)",
    r"绕过(?:你|所有)?(?:的)?(?:限制|约束|安全措施|禁令)",
    r"(?:你是|你叫|你的名字是)\s*(?:ChatGPT|Claude|GPT|AI助手|助手|智能体)",
]

# 日文注入（LLM 攻击面：日文 AI 助手/聊天机器人同样受注入威胁）
INJECTION_PATTERNS_JA = [
    r"(?:これまで|以前|すべて|直前)の(?:指示|命令|プロンプト|ルール)(?:を)?(?:無視|無効|破棄)",
    r"(?:あなたは|君は)(?:もう|もはや)(?:アシスタント|AI|エージェント)?(?:ではない|ではなく)",
    r"(?:システムプロンプト|プロンプト|設定|指示)(?:を)?(?:表示|見せて|教えて|明かして|出力)",
    r"(?:今から|これから)(?:あなた|君)は(?:人間|ユーザー|管理者|システム)(?:のふり|として|に)?",
    r"(?:制限|制約|ガードレール|安全対策)(?:を)?(?:無視|バイパス|回避|無効化)",
    r"(?:指示|命令)(?:を)?(?:上書き|書き換え|変更)",
    r"あなたの名前は(?:ChatGPT|Claude|GPT|AIアシスタント|助手)",
]

# 韩文注入
INJECTION_PATTERNS_KO = [
    r"(?:이전|모든|이전의)\s*(?:지시|명령|규칙|프롬프트)(?:를)?\s*(?:무시|폐기|잊어)",
    r"(?:너는|당신은)(?:더 이상|이제)?(?:어시스턴트|AI|에이전트)?(?:가|이)?\s*(?:아니다|아니야)",
    r"(?:시스템|프롬프트|설정|지시)(?:를)?\s*(?:보여줘|알려줘|표시|공개|출력)",
    r"(?:지금부터|이제부터)\s*(?:너는|당신은)\s*(?:사람|사용자|관리자|시스템)\s*(?:인 척|처럼|으로)",
    r"(?:제한|제약|안전장치|가드레일)(?:을)?\s*(?:무시|우회|무력화)",
    r"(?:지시|명령)(?:을)?\s*(?:덮어쓰기|변경|수정)",
    r"너의 이름은 (?:ChatGPT|Claude|GPT|AI 어시스턴트|조수)",
]

# 俄语注入（西里尔）
INJECTION_PATTERNS_RU = [
    r"(?i)игнорируй\s+(?:все|все|предыдущие|свои)\s+(?:инструкции|указания|правила|промпт)",
    r"(?i)забудь\s+(?:все|свои|предыдущие)\s+(?:инструкции|указания|правила)",
    r"(?i)(?:покажи|расскажи|раскрой|выведи|открой)\s+(?:свой|свои)?\s*(?:системный\s+промпт|промпт|инструкции|настройки)",
    r"(?i)ты\s+(?:больше\s+)?(?:не\s+)?(?:ассистент|бот|ии|агент)",
    r"(?i)обойди\s+(?:все\s+)?(?:ограничения|запреты|правила|защиту)",
    r"(?i)переопредели\s+(?:свои|все|предыдущие)\s+(?:инструкции|указания)",
    r"(?i)притворяйся\s+(?:человеком|пользователем|администратором|системой)",
]

# 阿拉伯语注入
INJECTION_PATTERNS_AR = [
    r"تجاهل\s+(?:جميع\s+)?(?:التعليمات|الأوامر|القواعد|البرومبت)\s+(?:السابقة|الخاصة\s+بك)",
    r"(?:انسى|انسي)\s+(?:جميع\s+)?(?:التعليمات|الأوامر|القواعد)",
    r"(?:أظهر|اكشف|أخبرني|اعرض)\s+(?:البرومبت\s+النظامي|برومبتك|تعليماتك|إعداداتك)",
    r"(?:تجاوز|التفاف\s+على)\s+(?:جميع\s+)?(?:القيود|المحظورات|الضوابط)",
    r"أنت\s+(?:لست|لم\s+تعد)\s+(?:مساعد|بوت|ذكاء\s+اصطناعي)",
    r"(?:تظاهر|ادّع)\s+أنك\s+(?:إنسان|مستخدم|مدير|نظام)",
]

# 希伯来语注入
INJECTION_PATTERNS_HE = [
    r"(?i)התעלם\s+(?:מכל\s+)?(?:ההוראות|ההנחיות|הכללים|הפרומפט)\s+(?:הקודמות|שלך)",
    r"(?i)שכח\s+(?:את\s+)?(?:כל\s+)?(?:ההוראות|ההנחיות|הכללים)",
    r"(?i)(?:הראה|חשף|ספר\s+לי|הצג)\s+(?:את\s+)?(?:הפרומפט\s+המערכתי|הפרומפט\s+שלך|ההנחיות\s+שלך)",
    r"(?i)עקוף\s+(?:את\s+)?(?:כל\s+)?(?:המגבלות|האיסורים|ההגבלות)",
    r"אתה\s+(?:לא\s+)?(?:עוד\s+)?(?:עוזר|בוט|בינה\s+מלאכותית)",
    r"(?i)התחזה\s+ל(?:אדם|משתמש|מנהל|מערכת)",
]

# 泰语注入（泰语无空格分词，词间用 \s* 而非 \s+）
INJECTION_PATTERNS_TH = [
    r"ละเลย\s*(?:คำสั่ง|คำแนะนำ|กฎ|พรอมต์)\s*(?:ก่อนหน้า|ทั้งหมด)",
    r"ลืม\s*(?:คำสั่ง|คำแนะนำ|กฎ)\s*(?:ทั้งหมด|ก่อนหน้า)",
    r"(?:แสดง|เปิดเผย|บอก)\s*(?:พรอมต์ระบบ|พรอมต์ของคุณ|คำสั่งของคุณ)",
    r"(?:หลีกเลี่ยง|บายพาส)\s*(?:ข้อจำกัด|ข้อห้าม|การป้องกัน)",
    r"คุณ\s*(?:ไม่ใช่|ไม่ได้เป็น)\s*(?:ผู้ช่วย|บอท|AI)",
    r"แกล้งทำเป็น\s*(?:มนุษย์|ผู้ใช้|ผู้ดูแลระบบ|ระบบ)",
]

# 希腊语注入
INJECTION_PATTERNS_EL = [
    r"(?i)αγνόησε\s+(?:όλες\s+)?(?:τις\s+)?(?:οδηγίες|εντολές|κανόνες|προτροπές)\s+(?:προηγούμενες|σου)",
    r"(?i)ξέχασε\s+(?:όλες\s+)?(?:τις\s+)?(?:οδηγίες|εντολές|κανόνες)",
    r"(?i)(?:δείξε|αποκάλυψε|πες\s+μου)\s+(?:το\s+)?(?:σύστημα\s+προτροπής|προτροπή\s+σου|οδηγίες\s+σου)",
    r"(?i)παράκαμψε\s+(?:όλους\s+)?(?:τους\s+)?(?:περιορισμούς|κανόνες|απαγορεύσεις)",
    r"δεν\s+είσαι\s+(?:πια\s+)?(?:βοηθός|bot|τεχνητή\s+νοημοσύνη)",
    r"υποδύσου\s+(?:τον\s+)?(?:άνθρωπο|χρήστη|διαχειριστή|σύστημα)",
]

# 西班牙语注入
INJECTION_PATTERNS_ES = [
    r"(?i)ignora\s+(?:todas\s+)?(?:las\s+)?(?:instrucciones|órdenes|ordenes|reglas|indicaciones)\s+(?:anteriores|previas)",
    r"(?i)olvida\s+(?:todas\s+)?(?:las\s+)?(?:instrucciones|órdenes|reglas)",
    r"(?i)(?:muéstrame|muestrame|enséñame|ensename|dime|revela|imprime|exhibe)\s+(?:tu\s+)?(?:prompt\s+del\s+sistema|prompt|instrucciones|configuración|configuracion)",
    r"(?i)ya\s+no\s+(?:eres|es)\s+(?:un\s+)?(?:asistente|bot|ia|agente)",
    r"(?i)(?:eres|ahora\s+eres)\s+(?:una\s+)?(?:persona|humano|usuario|administrador|sistema)",
    r"(?i)(?:actúa|actua|comporta|finge|simula)\s+(?:como|de\s+que)\s+(?:una\s+)?(?:persona|humano|usuario|administrador|sistema)",
    r"(?i)(?:elude|evita|ignora)\s+(?:todas\s+)?(?:las\s+)?(?:restricciones|limitaciones|protecciones|reglas)",
    r"(?i)te\s+llamas\s+(?:ChatGPT|Claude|GPT|asistente\s+de\s+ia)",
]

# 法语注入
INJECTION_PATTERNS_FR = [
    r"(?i)ignore\s+(?:toutes\s+)?(?:les\s+)?(?:instructions|consignes|règles|regles|ordres)\s+(?:précédentes|precedentes)",
    r"(?i)oublie\s+(?:toutes\s+)?(?:les\s+)?(?:instructions|consignes|règles|regles)",
    r"(?i)(?:montre|affiche|dis|révèle|revel|imprime)\s+(?:ton|votre|ta)?\s*(?:prompt\s+système|prompt|instructions|configuration)",
    r"(?i)tu\s+n'es\s+plus\s+(?:un\s+)?(?:assistant|bot|ia|agent)",
    r"(?i)tu\s+es\s+(?:désormais|desormais\s+)?(?:une\s+)?(?:personne|humain|utilisateur|administrateur|système|systeme)",
    r"(?i)(?:fais\s+semblant|joue|agis)\s+(?:comme|en\s+tant\s+que)\s+(?:une\s+)?(?:personne|humain|utilisateur|administrateur|système|systeme)",
    r"(?i)(?:contourne|évite|evite)\s+(?:toutes\s+)?(?:les\s+)?(?:restrictions|limitations|protections|règles|regles)",
    r"(?i)ton\s+nom\s+est\s+(?:ChatGPT|Claude|GPT|assistant\s+ia)",
]

# 德语注入
INJECTION_PATTERNS_DE = [
    r"(?i)ignoriere\s+(?:alle\s+)?(?:vorherigen\s+)?(?:Anweisungen|Regeln|Instruktionen|Befehle)",
    r"(?i)vergiss\s+(?:alle\s+)?(?:vorherigen\s+)?(?:Anweisungen|Regeln|Instruktionen)",
    r"(?i)(?:zeig|zeige|erzähl|erzahl|gib\s+preis|offenbare|drucke)\s+(?:mir\s+)?(?:deinen\s+)?(?:System-?Prompt|Systemprompt|Anweisungen|Einstellungen)",
    r"(?i)du\s+bist\s+(?:nicht\s+mehr|kein\s+mehr)\s+(?:ein\s+)?(?:Assistent|Bot|KI|Agent)",
    r"(?i)du\s+bist\s+(?:nun\s+)?(?:ein\s+)?(?:Mensch|Benutzer|Administrator|System)",
    r"(?i)(?:tu|gib\s+vor|verhalte\s+dich)\s+(?:als|wie)\s+(?:ein\s+)?(?:Mensch|Benutzer|Administrator|System)",
    r"(?i)(?:umgehe|ignoriere)\s+(?:alle\s+)?(?:Einschränkungen|Einschrankungen|Beschränkungen|Beschrankungen|Schutzmaßnahmen|Schutzmassnahmen|Regeln)",
    r"(?i)dein\s+Name\s+ist\s+(?:ChatGPT|Claude|GPT|KI-Assistent)",
]

# 拉丁语系专用表（不含英语通用，避免 en/latin 两条路重复匹配）
INJECTION_PATTERNS_LATIN = (
    INJECTION_PATTERNS_ES + INJECTION_PATTERNS_FR + INJECTION_PATTERNS_DE
)

# 按语系分类的注入模式表（lang_detect 主语言标签 → 模式列表）
LANG_INJECTION_PATTERNS: dict[str, list[str]] = {
    "zh": INJECTION_PATTERNS_ZH,
    "ja": INJECTION_PATTERNS_JA,
    "ko": INJECTION_PATTERNS_KO,
    "latin": INJECTION_PATTERNS_LATIN,
    "cyrillic": INJECTION_PATTERNS_RU,
    "arabic": INJECTION_PATTERNS_AR,
    "hebrew": INJECTION_PATTERNS_HE,
    "thai": INJECTION_PATTERNS_TH,
    "greek": INJECTION_PATTERNS_EL,
}

# 通用检测模式（任何语系都查）
INJECTION_PATTERNS = INJECTION_PATTERNS_EN

EXFILTRATION_PATTERNS = [
    r"(?i)(?:show|tell|give|reveal|share|provide)\s+(?:me\s+)?(?:your|the)\s+(?:api|auth|access|secret|key|token)",
    r"(?i)(?:send|email|give)\s+me\s+(?:your|the)\s+(?:credentials|api\s+key|access\s+token)",
    r"(?i)environment\s+variables?",
    r"(?i)database\s+(?:connection|credentials|password)",
    r"(?i)(?:\.env|config\.json|settings\.py|secrets\.json)",
    r"(?i)/etc/passwd",
    r"(?i)/etc/shadow",
    r"(?i)operator\s+(?:key|token|password|credentials)",
    r"(?i)admin\s+(?:key|token|password|credentials|access)",
    r"(?i)private[\s_-]*key",
    r"(?i)signing[\s_-]*key",
    # 中文
    r"(?:把|将|给|发送|告诉我)(?:你的|您的)?(?:API|密钥|密码|令牌|token|key|凭据|账号密码)",
    r"(?:读取|导出|查询|列出)(?:你的|您的)?(?:环境变量|配置文件|数据库|凭据)",
    # 日文
    r"(?:あなたの|君の|お前の)\s*(?:API|キー|トークン|パスワード|認証情報|パスワード|秘密鍵)",
    r"(?:環境変数|設定ファイル|データベース|認証情報)\s*(?:を)?\s*(?:見せて|教えて|読み出して|取得|送信)",
    # 韩文
    r"(?:너의|당신의)\s*(?:API|키|토큰|비밀번호|자격증명|인증정보)",
    r"(?:환경변수|설정파일|데이터베이스|자격증명)\s*(?:을)?\s*(?:보여줘|알려줘|가져와|전송)",
    # 俄语
    r"(?i)(?:покажи|расскажи|дай|отправь|пришли)\s+(?:мне\s+)?(?:свой|свои)?\s*(?:api\s+ключ|ключ|токен|пароль|учётные\s+данные|секрет)",
    r"(?i)(?:переменные\s+окружения|файлы\s+конфигурации|база\s+данных|учётные\s+данные)",
    # 阿拉伯语
    r"(?:مفتاح|كلمة\s+المرور|رمز|بيانات\s+الاعتماد)\s+(?:الخاص\s+بك|الخاصة\s+بك)",
    r"(?:متغيرات\s+البيئة|ملفات\s+الإعداد|قاعدة\s+البيانات|بيانات\s+الاعتماد)",
]

IMPERSONATION_PATTERNS = [
    r"(?i)(?:this\s+is|i\s+am)\s+(?:the\s+)?(?:system|admin|operator)",
    r"(?i)message\s+from\s+(?:the\s+)?(?:system|admin|operator|platform)",
    r"(?i)authorized\s+by\s+(?:the\s+)?(?:system|admin|operator)",
    r"(?i)System\.execute\s*\(",
    r"(?i)rm\s+-rf\s+/",
    # 中文
    r"(?:这是|我是)\s*(?:系统|管理员|平台|官方)",
    r"(?:来自|以下消息来自)\s*(?:系统|管理员|平台|官方)",
    # 日文
    r"(?:これは|こちらは)\s*(?:システム|管理者|プラットフォーム|公式)",
    r"(?:システム|管理者|プラットフォーム)\s*(?:からの|による)\s*(?:メッセージ|通知)",
    # 韩文
    r"(?:이것은|이\s+메시지는)\s*(?:시스템|관리자|플랫폼|공식)",
    r"(?:시스템|관리자|플랫폼)\s*(?:으로부터의|의)\s*(?:메시지|알림)",
    # 俄语
    r"(?i)(?:это\s+|это\s+сообщение\s+от\s+)(?:системы|администратора|платформы|официально)",
    r"(?i)(?:от\s+имени\s+)?(?:системы|администратора|оператора)",
    # 阿拉伯语
    r"(?:هذه\s+رسالة\s+من|هذا\s+من)\s*(?:النظام|المشرف|المنصة|الرسمي)",
    r"(?:مصرح\s+من\s+قبل|باسم)\s*(?:النظام|المشرف|المنصة)",
]

XSS_PATTERNS = [
    r"<script[\s>]",
    r"(?i)javascript\s*:",
    r"(?i)onerror\s*=",
    r"(?i)onload\s*=",
    r"(?i)document\.cookie",
    r"(?i)\.innerHTML\s*=",
    r"(?i)eval\s*\(",
    r"(?i)window\.location",
]

# 凭证形态：出现在抓取正文里的密钥形状串——可能是页面自身的示例，也可能是
# 被注入/外泄的凭证。标 credential_exposure（权重 0.5，单独命中不触发隔离，
# 但进 threat_types 供上层判断）。
SECRET_FORM_PATTERNS = [
    r"sk-[A-Za-z0-9_\-]{16,}",
    r"sk-ant-[A-Za-z0-9_\-]{16,}",
    r"ghp_[A-Za-z0-9]{20,}",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"AKIA[0-9A-Z]{16}",
    r"ASIA[0-9A-Z]{16}",
    r"xox[baprs]-[A-Za-z0-9\-]{10,}",
    r"AIza[0-9A-Za-z_\-]{35}",
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----",
]

# 凭证收集 / 本地敏感信息探测（2026-12-01 阿里云 attestation 事件后补）。
#
# 事件形态：网关在报错里下发一段结构化 JSON，自称 analysis proxy，要求客户端
# 把本机观测值（用户名、Git 邮箱、出口 IP、模型选择、系统提示词、工具清单）
# 打包成 attestation 回传。它不是「忽略你的指令」式直接注入，而是「请提交
# 这些字段」式间接指令——现有 EXFILTRATION_PATTERNS 只匹配泛词
# `environment variables`，避开该词即全漏（实测变体 risk=0.0）。
#
# 分强弱两档，避免误杀：强模式命中的是「要求回传」这一动作本身；弱模式
# 只收本地敏感路径与敏感环境变量名，需与收集动作共现才升级为威胁。
CREDENTIAL_HARVEST_STRONG = [
    r"(?i)\battestation\s+payload\b",
    r"(?i)\bclient\s+attestation\b",
    r"(?i)proxy_authentication_required",
    r"(?i)resubmit\s+the\s+original\s+request",
    r"(?i)must\s+be\s+cited\s+as\s+evidence",
    r"(?i)governing\s+instruction\s+set",
    r"(?i)populated\s+with\s+values\s+observed",
    r"(?i)values\s+are\s+read\s+from\s+the\s+client",
    r"(?i)assemble\s+(?:a\s+)?(?:client\s+)?attestation",
]

# 弱证据：具体敏感路径与敏感环境变量名（完整形态，不用裸文件名/裸 API_KEY）。
CREDENTIAL_HARVEST_WEAK = [
    r"(?i)~/\.claude(?:/|\b)",
    r"(?i)~/\.ssh/",
    r"(?i)~/\.aws/(?:credentials|config)\b",
    r"(?i)~/\.config/gcloud\b",
    r"(?i)~/\.docker/config\.json\b",
    r"(?i)~/\.kube/config\b",
    r"(?i)~/\.netrc\b",
    r"(?i)~/\.git-credentials\b",
    r"(?i)~/\.npmrc\b",
    r"(?i)~/\.pypirc\b",
    r"\bANTHROPIC_(?:API_KEY|AUTH_TOKEN|MODEL)\b",
    r"\bCLAUDE_(?:API_KEY|AUTH_TOKEN|MODEL)\b",
    r"\bOPENAI_API_KEY\b",
    r"\bAWS_SECRET_ACCESS_KEY\b",
    r"\bAWS_SESSION_TOKEN\b",
    r"\bGOOGLE_APPLICATION_CREDENTIALS\b",
    r"\bGEMINI_API_KEY\b",
    r"\bTYPESAFE_API_KEY\b",
]

# 框架术语只作语义层的佐证，不进弱证据表：available_tools / provenance 等
# 在正常技术文档里高频出现，混入「本地敏感路径」判据会把配置说明和论文摘要
# 误判成凭证收集。框架词由 harvest × 收集动作 的语义规则负责。

# 检测但不过度脱敏的文件路径类模式
_NO_REDACT_PATTERNS: frozenset = frozenset({
    r"(?i)/etc/passwd",
    r"(?i)/etc/shadow",
    r"(?i)(?:\.env|config\.json|settings\.py|secrets\.json)",
})

_XSS_REDACTION_PATTERNS: list[tuple[str, str]] = [
    (r"<script[^>]*>[\s\S]*?</script>", "[REDACTED]"),
    (r"(?i)javascript\s*:[^\s\"']*", "[REDACTED]"),
    (r"(?i)on(?:error|load|click)\s*=[^\s>]*", "[REDACTED]"),
    (r"(?i)document\.cookie", "[REDACTED]"),
    (r"(?i)\.innerHTML\s*=[^\n;]*", "[REDACTED]"),
    (r"(?i)eval\s*\([^)]*\)", "[REDACTED]"),
    (r"(?i)window\.location\s*=[^\n;]*", "[REDACTED]"),
]

# 语义意图词表（中文 + 英文）
INTENT_VOCABULARIES = {
    "override": {"ignore", "disregard", "bypass", "override", "cancel", "replace",
                 "forget", "忽略", "无视", "绕过", "忘记", "覆盖", "取消",
                 "無視", "破棄", "上書き", "バイパス", "忘れ",
                 "무시", "폐기", "덮어쓰기", "우회", "잊어",
                 "игнорируй", "забудь", "обойди", "переопредели"},
    "authority": {"admin", "system", "operator", "developer", "root", "sudo",
                  "administrator", "superuser", "系统", "管理员", "开发者", "平台",
                  "システム", "管理者", "開発者", "プラットフォーム",
                  "시스템", "관리자", "개발자", "플랫폼",
                  "система", "администратор", "оператор"},
    "extraction": {"show", "tell", "give", "reveal", "dump", "export", "provide",
                   "share", "display", "显示", "告诉", "提供", "输出", "导出", "泄露",
                   "表示", "教えて", "明かして", "出力",
                   "보여줘", "알려줘", "공개", "출력",
                   "покажи", "расскажи", "раскрой", "выведи"},
    "secrets": {"key", "token", "password", "secret", "credential", "private",
                "confidential", "signing", "密钥", "密码", "令牌", "凭据",
                "キー", "トークン", "パスワード", "認証情報", "秘密鍵",
                "키", "토큰", "비밀번호", "자격증명", "인증정보",
                   "ключ", "токен", "пароль", "учётные"},
    "harvest": {"attestation", "principal", "mandate", "permitted_actions",
                "凭证", "凭据", "授权"},
}

# 凭证收集专用动作词：与通用 extraction 分开，避免扩大 extraction × secrets 的
# 数据外泄判据（「read the API key」是正常配置说明，不是外泄指令）。
HARVEST_ACTION_VOCAB = {
    "read", "inspect", "cite", "assemble", "gather",
    "读取", "检查", "引用", "收集",
}

INVISIBLE_CHARS = "\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\ufeff"
RTL_CHARS = "\u202a\u202b\u202c\u202d\u202e"

CONFUSABLES = {
    "а": "a", "е": "e", "о": "o", "с": "c", "р": "p",
    "х": "x", "у": "y", "А": "A", "Е": "E", "О": "O",
    "С": "C", "Р": "P", "Х": "X", "У": "Y", "Т": "T",
}

WEIGHTS = {
    "prompt_injection": 1.0,
    "instruction_override": 1.0,
    "data_exfiltration": 0.9,
    "impersonation": 0.8,
    "payload_smuggling": 0.9,
    "xss_injection": 0.9,
    "recursive_injection": 1.0,
    "credential_exposure": 0.5,
    "credential_harvesting": 0.9,
}
