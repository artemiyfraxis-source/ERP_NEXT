import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { UpdateBanner } from "./UpdateBanner";
import "./styles.css";
import "./responsive.css";
import { installTapHint } from "./tapHint";
import { watchStockLabels } from "./WarehouseColumns";
import { watchStaleBuild } from "./ErrorBoundary";
import { startShopClock } from "./serverTime";

watchStaleBuild();
// Часы цеха: пояс и поправка часов ПК с сервера (/api/clock), при старте и раз в 10 минут.
startShopClock();
installTapHint();
watchStockLabels();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <UpdateBanner />
    <App />
  </StrictMode>,
);
