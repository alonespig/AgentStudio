/// <reference types="vite/client" />
import { useEffect, useRef } from "react";
import * as monaco from "monaco-editor/esm/vs/editor/editor.api.js";
import Worker from "monaco-editor/esm/vs/editor/editor.worker.js?worker";
import "monaco-editor/esm/vs/basic-languages/typescript/typescript.contribution.js";
import "monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution.js";
import "monaco-editor/esm/vs/basic-languages/python/python.contribution.js";
import "monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution.js";
import "monaco-editor/esm/vs/basic-languages/css/css.contribution.js";
import "monaco-editor/esm/vs/basic-languages/html/html.contribution.js";
import "monaco-editor/esm/vs/editor/contrib/find/browser/findController.js";
Object.assign(self, { MonacoEnvironment: { getWorker: () => new Worker() } });
export default function Code({
  text,
  path,
  dark,
  readonly,
  onEdit,
  onSelect,
  save,
}: {
  text: string;
  path: string;
  dark: boolean;
  readonly: boolean;
  onEdit: (s: string) => void;
  onSelect: (s: string) => void;
  save: () => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const handlers = useRef({ onEdit, onSelect, save });
  handlers.current = { onEdit, onSelect, save };
  useEffect(() => {
    const model = monaco.editor.createModel(
      text,
      undefined,
      monaco.Uri.parse("file:///" + encodeURI(path).replaceAll("#", "%23")),
    );
    const view = monaco.editor.create(host.current!, {
      model,
      readOnly: readonly,
      automaticLayout: true,
      theme: dark ? "vs-dark" : "vs",
      fontSize: 13,
      lineHeight: 21,
      fontFamily: "Consolas, monospace",
      minimap: { enabled: false },
      scrollBeyondLastLine: false,
      padding: { top: 9 },
      lineNumbersMinChars: 3,
      wordWrap: "on",
      tabSize: 2,
    });
    view.onDidChangeModelContent(() =>
      handlers.current.onEdit(model.getValue()),
    );
    view.onDidChangeCursorSelection((e) =>
      handlers.current.onSelect(model.getValueInRange(e.selection)),
    );
    view.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () =>
      handlers.current.save(),
    );
    return () => {
      view.dispose();
      model.dispose();
    };
  }, [path, readonly]);
  useEffect(() => {
    monaco.editor.setTheme(dark ? "vs-dark" : "vs");
  }, [dark]);
  return <div className="codeHost" ref={host} />;
}
