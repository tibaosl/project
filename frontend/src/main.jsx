import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { ThemeProvider } from "./context/ThemeContext";
// 字體跟著程式打包（離線也一樣）：中文 Noto Sans TC、標題跟大數字 Be Vietnam Pro、內文 Inter
import "@fontsource-variable/noto-sans-tc";
import "@fontsource-variable/inter";
import "@fontsource/be-vietnam-pro/500.css";
import "@fontsource/be-vietnam-pro/600.css";
import "@fontsource/be-vietnam-pro/700.css";
import "./styles/global.css";
import "./styles/layout.css";
import "./styles/shell.css";

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <ThemeProvider>
      <App />
    </ThemeProvider>
  </React.StrictMode>
);
