import { useEffect, useRef } from "react";
import { TOUR, TOUR_UI, type Lang } from "./i18n";

interface Props {
  step: number;
  lang: Lang;
  setLang: (l: Lang) => void;
  setStep: (n: number) => void;
  onClose: () => void;
}

/** First-open guided tour. Welcome and closing steps are centred dialogs; middle steps sit at the bottom so the section they describe stays visible. */
export default function Tour({ step, lang, setLang, setStep, onClose }: Props) {
  const s = TOUR[step];
  const last = step === TOUR.length - 1;
  const nextRef = useRef<HTMLButtonElement>(null);
  const t = (k: string) => TOUR_UI[k][lang];

  useEffect(() => {
    nextRef.current?.focus();
  }, [step]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowRight") step < TOUR.length - 1 ? setStep(step + 1) : onClose();
      else if (e.key === "ArrowLeft" && step > 0) setStep(step - 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [step, setStep, onClose]);

  const centred = s.tab === null;
  return (
    <div className={"tour-layer" + (centred ? " centred" : "")}>
      {centred && <div className="tour-backdrop" onClick={onClose} aria-hidden="true" />}
      <div className="tour-card" role="dialog" aria-modal={centred} aria-labelledby="tour-title" lang={lang === "gu" ? "gu" : "en"}>
        <div className="tour-top">
          <span className="tour-step">{t("step")} {step + 1} {t("of")} {TOUR.length}</span>
          <button className="link" onClick={() => setLang(lang === "en" ? "gu" : "en")} aria-label="Change language">{t("lang")}</button>
        </div>
        <h2 id="tour-title"><span aria-hidden="true">{s.icon}</span> {s.title[lang]}</h2>
        {s.body[lang].map((p, i) => <p key={i}>{p}</p>)}
        <div className="tour-dots" aria-hidden="true">{TOUR.map((_, i) => <i key={i} className={i === step ? "on" : i < step ? "done" : ""} />)}</div>
        <div className="tour-actions">
          <button className="link" onClick={onClose}>{t("skip")}</button>
          <span className="spacer" />
          {step > 0 && <button className="btn" onClick={() => setStep(step - 1)}>{t("back")}</button>}
          <button ref={nextRef} className="btn primary" onClick={() => (last ? onClose() : setStep(step + 1))}>{last ? t("finish") : t("next")}</button>
        </div>
      </div>
    </div>
  );
}
