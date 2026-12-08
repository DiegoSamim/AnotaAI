import { createRoot } from "react-dom/client";
import { useDictation } from "./use-dictation.js";
import { useOrderFlow } from "./use-order-flow.js";
import { Header } from "./components/Header.jsx";
import { Hero } from "./components/Hero.jsx";
import { RecordCard } from "./components/RecordCard.jsx";
import "./styles.css";

function App() {
  const { state, message, transcript, toggle } = useDictation();
  const flow = useOrderFlow(state, transcript);
  const processing = flow.agent === "active" || flow.automation === "active" || flow.busy;
  const busy = ["loading", "permission", "finishing", "unsupported"].includes(state) || processing;

  return (
    <>
      <Header />
      <main className="shell desk">
        <Hero state={state} message={message} busy={busy} onToggle={toggle} />
        <RecordCard
          state={state}
          transcript={transcript}
          flow={flow}
          onRetry={flow.retry}
          onRecordAgain={toggle}
          onAnswer={flow.answer}
          onIntent={flow.chooseIntent}
          onConfirm={flow.confirm}
          onCancel={flow.cancel}
        />
      </main>
    </>
  );
}

createRoot(document.getElementById("root")).render(<App />);
