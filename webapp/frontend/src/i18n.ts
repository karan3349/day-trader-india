export type Lang = "en" | "gu";

export interface TourStep {
  tab: string | null;
  icon: string;
  title: Record<Lang, string>;
  body: Record<Lang, string[]>;
}

/** The first-open tour. Plain words, one idea per step. Gujarati and English are both written out; nothing is machine-translated at run time. */
export const TOUR: TourStep[] = [
  {
    tab: null, icon: "👋",
    title: { en: "Welcome to your NSE desk", gu: "તમારા NSE ડેસ્કમાં સ્વાગત છે" },
    body: {
      en: ["This desk helps you decide what to LOOK AT on the NSE today: news, price moves and risk checks in one place.",
           "It never places, changes or cancels an order. You always decide, and trade in your own broker app.",
           "This quick tour takes about a minute. Use Next, or Skip any time."],
      gu: ["આ ડેસ્ક તમને NSE માં આજે શું જોવું તે નક્કી કરવામાં મદદ કરે છે: સમાચાર, ભાવની ચાલ અને જોખમ ચકાસણી એક જ જગ્યાએ.",
           "તે ક્યારેય ઓર્ડર મૂકતું, બદલતું કે રદ કરતું નથી. નિર્ણય હંમેશા તમારો, અને ટ્રેડ તમારી બ્રોકર એપમાં.",
           "આ ટૂર લગભગ એક મિનિટની છે. Next દબાવો, અથવા ગમે ત્યારે Skip કરો."],
    },
  },
  {
    tab: "overview", icon: "◎",
    title: { en: "Overview: today at a glance", gu: "Overview: આજનું ટૂંકું ચિત્ર" },
    body: {
      en: ["Start here. The big sentence tells you the answer in plain words, for example 'No trade idea is ready right now'.",
           "Below it: is the market open, what the Nifty is doing, and anything that needs your attention."],
      gu: ["અહીંથી શરૂ કરો. મોટું વાક્ય સીધા શબ્દોમાં જવાબ આપે છે, જેમ કે 'હમણાં કોઈ ટ્રેડ આઇડિયા તૈયાર નથી'.",
           "તેની નીચે: માર્કેટ ખુલ્લું છે કે નહીં, Nifty શું કરે છે, અને શું ધ્યાન માંગે છે."],
    },
  },
  {
    tab: "candidates", icon: "✔",
    title: { en: "Trade ideas (candidates)", gu: "ટ્રેડ આઇડિયા (candidates)" },
    body: {
      en: ["Each idea has a state: CANDIDATE = every rule matches now. CONDITIONAL = waiting for a trigger. WATCH = only keep an eye. NO TRADE = not now. INVALIDATED = the setup broke.",
           "An idea needs fresh news, a price breakout and a passed risk check. News alone is never enough."],
      gu: ["દરેક આઇડિયાની એક સ્થિતિ છે: CANDIDATE = બધા નિયમો હમણાં મળે છે. CONDITIONAL = ટ્રિગરની રાહ. WATCH = ફક્ત નજર રાખો. NO TRADE = હમણાં નહીં. INVALIDATED = સેટઅપ તૂટી ગયું.",
           "આઇડિયા માટે તાજા સમાચાર, ભાવનો બ્રેકઆઉટ અને પાસ થયેલી જોખમ ચકાસણી જોઈએ. ફક્ત સમાચાર ક્યારેય પૂરતા નથી."],
    },
  },
  {
    tab: "discovery", icon: "🔭",
    title: { en: "Stock discovery", gu: "સ્ટોક ડિસ્કવરી" },
    body: {
      en: ["Every morning the app reads the Nifty trend, which sectors are strong, and gives each stock a score out of 8.",
           "The market regime tiles explain the Nifty's mood (trend, volatility). The list is a READING LIST, not a buy signal: our tests found no proven edge in it."],
      gu: ["રોજ સવારે એપ Nifty નો ટ્રેન્ડ, કયા સેક્ટર મજબૂત છે તે વાંચે છે અને દરેક સ્ટોકને 8 માંથી સ્કોર આપે છે.",
           "Market regime ટાઇલ્સ Nifty નો મિજાજ (ટ્રેન્ડ, ઉતાર-ચડાવ) સમજાવે છે. યાદી વાંચવા માટે છે, ખરીદ સિગ્નલ નથી: અમારા ટેસ્ટમાં કોઈ સાબિત ફાયદો મળ્યો નથી."],
    },
  },
  {
    tab: "scans", icon: "📡",
    title: { en: "Scans", gu: "Scans" },
    body: {
      en: ["Daily scan: runs on yesterday's closing prices before the market opens.",
           "ORB scan (opening-range breakout): can only start about 09:35 IST, after the first 15 minutes of the day are complete.",
           "Each run shows how many stocks were scanned, how many worked, failed or were skipped."],
      gu: ["Daily scan: માર્કેટ ખુલતા પહેલા ગઈકાલના બંધ ભાવ પર ચાલે છે.",
           "ORB scan (ઓપનિંગ રેન્જ બ્રેકઆઉટ): દિવસની પહેલી 15 મિનિટ પૂરી થયા પછી, લગભગ સવારે 09:35 થી જ શરૂ થઈ શકે.",
           "દરેક રન બતાવે છે કે કેટલા સ્ટોક સ્કેન થયા, કેટલા ચાલ્યા, નિષ્ફળ ગયા કે છોડી દેવાયા."],
    },
  },
  {
    tab: "news", icon: "📰",
    title: { en: "News and 'Why this may matter'", gu: "સમાચાર અને 'Why this may matter'" },
    body: {
      en: ["Headlines from the feeds, with the source and time. Official exchange filings rank above ordinary headlines.",
           "Open one to read the analysis: what is a FACT from the text, what is only INFERENCE, the counterpoints and what would prove it wrong.",
           "'Waiting' means the analysis has not been written yet."],
      gu: ["ફીડમાંથી હેડલાઇન્સ, સ્ત્રોત અને સમય સાથે. એક્સચેન્જના સત્તાવાર ફાઇલિંગ સામાન્ય હેડલાઇન કરતાં ઉપર આવે.",
           "એક ખોલીને વિશ્લેષણ વાંચો: લખાણમાંથી શું હકીકત છે, શું ફક્ત અનુમાન છે, વિરોધી મુદ્દા અને શું ખોટું સાબિત કરશે.",
           "'Waiting' એટલે વિશ્લેષણ હજુ લખાયું નથી."],
    },
  },
  {
    tab: "trades", icon: "💼",
    title: { en: "My trades and alerts", gu: "મારા ટ્રેડ અને એલર્ટ" },
    body: {
      en: ["Record a trade you took yourself. The desk then watches its price against your stop and target.",
           "An alert means the PRICE crossed your level. It is not proof that your order was filled. Check your broker app."],
      gu: ["તમે જાતે લીધેલો ટ્રેડ અહીં નોંધો. પછી ડેસ્ક તમારા સ્ટોપ અને ટાર્ગેટ સામે ભાવ જુએ છે.",
           "એલર્ટનો અર્થ ભાવ તમારા લેવલને પાર થયો છે. તમારો ઓર્ડર ભરાયો તેનો પુરાવો નથી. બ્રોકર એપ તપાસો."],
    },
  },
  {
    tab: "system", icon: "🩺",
    title: { en: "System health and data freshness", gu: "સિસ્ટમ હેલ્થ અને ડેટા તાજગી" },
    body: {
      en: ["Every data source has a badge: LIVE = real-time feed. DELAYED = fresh enough but late (Yahoo is always delayed). STALE = too old. DEMO = sample data. UNAVAILABLE = the source failed.",
           "If a feed fails you will see 'feed unavailable', never a quiet empty list."],
      gu: ["દરેક ડેટા સ્ત્રોતનો એક બેજ છે: LIVE = રિયલ-ટાઇમ. DELAYED = તાજો પણ મોડો (Yahoo હંમેશા મોડો). STALE = બહુ જૂનો. DEMO = નમૂનો ડેટા. UNAVAILABLE = સ્ત્રોત બંધ.",
           "ફીડ નિષ્ફળ જાય તો 'feed unavailable' દેખાશે, ક્યારેય ચૂપચાપ ખાલી યાદી નહીં."],
    },
  },
  {
    tab: null, icon: "🛡",
    title: { en: "Safety and honest limits", gu: "સુરક્ષા અને પ્રામાણિક મર્યાદા" },
    body: {
      en: ["No orders are ever sent. Not financial advice: signals can fail and stops can slip.",
           "Our backtests found no proven edge in these rules, so use the desk to read, check risk and learn, not as an automatic signal.",
           "You can reopen this tour any time with the ? button at the top."],
      gu: ["કોઈ ઓર્ડર ક્યારેય મોકલાતો નથી. નાણાકીય સલાહ નથી: સિગ્નલ નિષ્ફળ જઈ શકે અને સ્ટોપ સરકી શકે.",
           "અમારા બેકટેસ્ટમાં આ નિયમોનો કોઈ સાબિત ફાયદો મળ્યો નથી, એટલે ડેસ્કને વાંચવા, જોખમ ચકાસવા અને શીખવા માટે વાપરો, ઓટોમેટિક સિગ્નલ તરીકે નહીં.",
           "ઉપરના ? બટનથી ગમે ત્યારે આ ટૂર ફરી ખોલી શકો."],
    },
  },
];

export const TOUR_UI: Record<string, Record<Lang, string>> = {
  next: { en: "Next", gu: "Next" }, back: { en: "Back", gu: "Back" }, skip: { en: "Skip tour", gu: "Skip tour" },
  finish: { en: "Finish", gu: "પૂર્ણ" }, step: { en: "Step", gu: "સ્ટેપ" }, of: { en: "of", gu: "માંથી" },
  lang: { en: "ગુજરાતી", gu: "English" },
};

/** One-paragraph help shown under each section title ("What is this?"). */
export const SECTION_HELP: Record<string, Record<Lang, string>> = {
  overview: { en: "A summary of the whole desk in plain words. If you only read one page, read this one.", gu: "આખા ડેસ્કનો સાદા શબ્દોમાં સારાંશ. એક જ પેજ વાંચવું હોય તો આ વાંચો." },
  candidates: { en: "Trade ideas that matched fresh news, a price breakout and a risk check. Most days there are none: that is normal and safe.", gu: "તાજા સમાચાર, ભાવ બ્રેકઆઉટ અને જોખમ ચકાસણી મળતા આઇડિયા. મોટાભાગના દિવસે કોઈ નથી હોતા: એ સામાન્ય અને સલામત છે." },
  discovery: { en: "A morning reading list built from the Nifty trend, sector strength and a score out of 8. It is not a buy signal.", gu: "Nifty ટ્રેન્ડ, સેક્ટર તાકાત અને 8 માંથી સ્કોર પરથી બનેલી સવારની વાંચવાની યાદી. ખરીદ સિગ્નલ નથી." },
  scans: { en: "Automatic searches for chart setups. Daily uses yesterday's close; ORB looks for a breakout of the first 15 minutes.", gu: "ચાર્ટ સેટઅપની ઓટોમેટિક શોધ. Daily ગઈકાલના બંધ ભાવ વાપરે છે; ORB પહેલી 15 મિનિટના બ્રેકઆઉટને શોધે છે." },
  news: { en: "Headlines and filings for the stocks the desk watches, each with its source, time and analysis.", gu: "ડેસ્ક જે સ્ટોક જુએ છે તેના હેડલાઇન અને ફાઇલિંગ, દરેક સાથે સ્ત્રોત, સમય અને વિશ્લેષણ." },
  trades: { en: "Trades you entered yourself, with price, profit or loss and your stop and target. Nothing here talks to a broker.", gu: "તમે જાતે નોંધેલા ટ્રેડ, ભાવ, નફો-નુકસાન અને સ્ટોપ-ટાર્ગેટ સાથે. અહીંથી બ્રોકર સાથે કોઈ વાત થતી નથી." },
  system: { en: "Are the data sources working and how fresh are they? Plus the history of every run, including failures.", gu: "ડેટા સ્ત્રોતો ચાલે છે કે નહીં અને કેટલા તાજા છે? સાથે દરેક રનનો ઇતિહાસ, નિષ્ફળતા સહિત." },
};
