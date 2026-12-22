import "./planLoadStates.css";

/* Загрузка и отказ в блоках «Производственного плана» (критика 22.12, P2): пока ответа нет — каркас, отказ — текст и
   «Повторить»; слова «пусто» экран говорит только после успешного ответа. */

export function LoadSkeleton({ rows = 4 }: { rows?: number }) {
  return <div className="load-skeleton" role="status" aria-label="Загрузка…">
    {Array.from({ length: rows }, (_, index) => <i key={index} aria-hidden="true" />)}
  </div>;
}

export function LoadFailure({ text, onRetry }: { text: string; onRetry: () => void }) {
  return <div className="error-banner load-failure" role="alert">
    <span>{text}</span>
    <button type="button" className="secondary small" onClick={onRetry}>Повторить</button>
  </div>;
}
