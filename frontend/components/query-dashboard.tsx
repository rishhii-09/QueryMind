"use client";

import {
  Activity,
  CheckCircle2,
  ChevronRight,
  Clipboard,
  Database,
  Loader2,
  Play,
  Search,
  Sparkles,
  Table2,
  Trash2,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

type QueryResponse = {
  sql: string;
  columns: string[];
  rows: any[][];
  retrieved_tables: string[];
  attempts: number;
  latency_ms: number;
  prompt_tokens: number;
  valid_sql: boolean;
  error: string | null;
  timings?: {
    schema_extraction_ms?: number;
    hybrid_retrieval_ms?: number;
    sql_generation_ms?: number;
    validation_db_execution_ms?: number;
  };
  trace_id?: string;
};

type Tab = "table" | "sql" | "trace";
type Difficulty = "Easy" | "Medium" | "Hard";

type LibraryQuestion = {
  id: number;
  question: string;
  difficulty: Difficulty;
};

type HistoryItem = {
  id: string;
  question: string;
  timestamp: string;
  use_retrieval: boolean;
  result: QueryResponse;
};

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function formatLatency(latencyMs: number): string {
  // Keep the API in milliseconds while presenting a readable second-based value.
  return `${(latencyMs / 1000).toFixed(2)}s`;
}

function syntaxHighlight(sql: string): React.ReactNode[] {
  const keywords = new Set([
    "SELECT", "FROM", "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER",
    "ON", "GROUP", "BY", "ORDER", "HAVING", "AS", "DISTINCT", "AVG",
    "COUNT", "SUM", "MIN", "MAX", "AND", "OR", "NOT", "NULL", "LIMIT",
  ]);
  const pattern = /('[^']*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_]+\b)/g;
  return sql.split(pattern).map((token, index) => {
    const upper = token.toUpperCase();
    if (keywords.has(upper)) {
      return <span key={index} className="text-indigo-300">{token}</span>;
    }
    if (token.startsWith("'")) {
      return <span key={index} className="text-emerald-300">{token}</span>;
    }
    if (/^\d/.test(token)) {
      return <span key={index} className="text-amber-300">{token}</span>;
    }
    return token;
  });
}

export default function QueryDashboard() {
  const [question, setQuestion] = useState("");
  const [useRetrieval, setUseRetrieval] = useState(true);
  const [result, setResult] = useState<QueryResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<Tab>("table");
  const [copied, setCopied] = useState(false);
  const [backendReady, setBackendReady] = useState(false);
  const [questions, setQuestions] = useState<LibraryQuestion[]>([]);
  const [difficultyFilter, setDifficultyFilter] = useState<"All" | Difficulty>("All");
  const [librarySearch, setLibrarySearch] = useState("");
  const [history, setHistory] = useState<HistoryItem[]>([]);

  useEffect(() => {
    fetch(`${API_URL}/api/health`)
      .then((response) => response.ok && setBackendReady(true))
      .catch(() => setBackendReady(false));
    fetch(`${API_URL}/api/questions`)
      .then((response) => response.json())
      .then((items: LibraryQuestion[]) =>
        setQuestions(
          items.map((item) => ({
            ...item,
            difficulty:
              item.difficulty.charAt(0).toUpperCase() +
              item.difficulty.slice(1).toLowerCase() as Difficulty,
          })),
        ),
      )
      .catch(() => setQuestions([]));

    try {
      const saved = JSON.parse(localStorage.getItem("querymind-history") || "[]");
      if (Array.isArray(saved)) setHistory(saved);
    } catch {
      setHistory([]);
    }
  }, []);

  const filteredQuestions = useMemo(() => {
    const search = librarySearch.trim().toLowerCase();
    return questions.filter(
      (item) =>
        (difficultyFilter === "All" || item.difficulty === difficultyFilter) &&
        (!search || item.question.toLowerCase().includes(search)),
    );
  }, [questions, difficultyFilter, librarySearch]);

  function saveHistory(data: QueryResponse, query: string) {
    const item: HistoryItem = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
      question: query,
      timestamp: new Date().toISOString(),
      use_retrieval: useRetrieval,
      result: data,
    };
    const next = [item, ...history].slice(0, 50);
    setHistory(next);
    localStorage.setItem("querymind-history", JSON.stringify(next));
  }

  function restoreHistory(item: HistoryItem) {
    setQuestion(item.question);
    setUseRetrieval(item.use_retrieval);
    setResult(item.result);
    setError(item.result.error);
    setActiveTab("table");
  }

  function deleteHistory(id: string) {
    const next = history.filter((item) => item.id !== id);
    setHistory(next);
    localStorage.setItem("querymind-history", JSON.stringify(next));
  }

  function clearHistory() {
    setHistory([]);
    localStorage.removeItem("querymind-history");
  }

  const chartData = useMemo(() => {
    if (!result?.rows.length) return [];
    const labelIndex = result.columns.findIndex(
      (column) => !/count|value|total|average|ratio|amount/i.test(column),
    );
    const numericIndex = result.columns.findIndex(
      (column) => /count|value|total|average|ratio|amount/i.test(column),
    );
    if (labelIndex < 0 || numericIndex < 0) return [];
    return result.rows.map((row) => ({
      label: String(row[labelIndex]),
      value: Number(row[numericIndex]) || 0,
    }));
  }, [result]);

  async function runQuery(query = question) {
    const trimmed = query.trim();
    if (!trimmed || loading) return;
    setQuestion(trimmed);
    setLoading(true);
    setError(null);
    setResult(null);
    setActiveTab("table");
    try {
      const response = await fetch(`${API_URL}/api/query`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: trimmed,
          use_retrieval: useRetrieval,
        }),
      });
      if (!response.ok) throw new Error(`Backend returned ${response.status}`);
      const data = (await response.json()) as QueryResponse;
      if (data.error) setError(data.error);
      setResult(data);
      saveHistory(data, trimmed);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Query failed");
    } finally {
      setLoading(false);
    }
  }

  async function copySql() {
    if (!result?.sql) return;
    await navigator.clipboard.writeText(result.sql);
    setCopied(true);
    setTimeout(() => setCopied(false), 1200);
  }

  return (
    <div className="min-h-screen bg-canvas text-slate-200">
      <div className="flex min-h-screen">
        <aside className="hidden w-72 shrink-0 border-r border-border bg-[#0d1218] p-5 lg:flex lg:flex-col">
          <div className="flex items-center gap-3">
            <div className="grid h-9 w-9 place-items-center rounded-lg bg-emerald text-[#04130d]">
              <Database size={19} />
            </div>
            <div>
              <div className="font-semibold text-white">QueryMind</div>
              <span className="rounded-full border border-indigo/40 bg-indigo/10 px-2 py-0.5 text-[10px] text-indigo-300">
                v2.1 Hybrid RAG
              </span>
            </div>
          </div>

          <div className="mt-8 rounded-xl border border-border bg-panel p-4">
            <div className="mb-3 flex items-center justify-between">
              <span className="text-xs font-medium text-slate-300">Hybrid RAG</span>
              <button
                type="button"
                aria-label="Toggle Hybrid RAG"
                onClick={() => setUseRetrieval((value) => !value)}
                className={`h-6 w-11 rounded-full p-1 transition ${useRetrieval ? "bg-emerald" : "bg-slate-700"}`}
              >
                <span className={`block h-4 w-4 rounded-full bg-white transition ${useRetrieval ? "translate-x-5" : ""}`} />
              </button>
            </div>
            <p className="text-[11px] leading-4 text-slate-500">BM25 + Vector + FK</p>
          </div>

          <div className="mt-8">
            <p className="mb-3 text-[10px] font-semibold uppercase tracking-[0.18em] text-slate-500">
              Question Library
            </p>
            <div className="relative mb-3">
              <Search size={13} className="absolute left-3 top-2.5 text-slate-600" />
              <input
                value={librarySearch}
                onChange={(event) => setLibrarySearch(event.target.value)}
                placeholder="Search questions..."
                className="w-full rounded-lg border border-border bg-canvas py-2 pl-8 pr-3 text-xs text-slate-300 outline-none placeholder:text-slate-600"
              />
            </div>
            <div className="mb-3 flex flex-wrap gap-1">
              {(["All", "Easy", "Medium", "Hard"] as const).map((difficulty) => (
                <button
                  key={difficulty}
                  type="button"
                  onClick={() => setDifficultyFilter(difficulty)}
                  className={`rounded-full px-2 py-1 text-[10px] ${difficultyFilter === difficulty ? "bg-emerald text-[#04130d]" : "border border-border text-slate-500"}`}
                >
                  {difficulty}
                </button>
              ))}
            </div>
            <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
              {filteredQuestions.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => runQuery(item.question)}
                  className="w-full rounded-xl border border-transparent p-3 text-left transition hover:border-border hover:bg-panel"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs leading-5 text-slate-300">{item.question}</span>
                    <ChevronRight size={14} className="shrink-0 text-slate-600" />
                  </div>
                  <span className={`mt-2 inline-block rounded-full px-2 py-0.5 text-[10px] ${item.difficulty === "Hard" ? "bg-indigo/15 text-indigo-300" : item.difficulty === "Medium" ? "bg-amber-400/10 text-amber-300" : "bg-emerald/10 text-emerald-300"}`}>
                    {item.difficulty}
                  </span>
                </button>
              ))}
              {filteredQuestions.length === 0 && (
                <p className="py-4 text-center text-xs text-slate-600">No questions found.</p>
              )}
            </div>
          </div>

          <div className="mt-6">
            <div className="mb-3 flex items-center justify-between">
              <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                History
              </p>
              {history.length > 0 && (
                <button
                  type="button"
                  onClick={clearHistory}
                  className="text-[10px] text-slate-600 hover:text-slate-300"
                >
                  Clear all
                </button>
              )}
            </div>
            <div className="max-h-44 space-y-2 overflow-y-auto pr-1">
              {history.map((item) => (
                <div
                  key={item.id}
                  className="group flex items-start gap-2 rounded-lg border border-transparent p-2 hover:border-border hover:bg-panel"
                >
                  <button
                    type="button"
                    onClick={() => restoreHistory(item)}
                    className="min-w-0 flex-1 text-left"
                  >
                    <p className="truncate text-xs text-slate-300">{item.question}</p>
                    <p className="mt-1 text-[10px] text-slate-600">
                      {new Date(item.timestamp).toLocaleString()}
                    </p>
                  </button>
                  <button
                    type="button"
                    aria-label={`Delete ${item.question}`}
                    onClick={() => deleteHistory(item.id)}
                    className="p-1 text-slate-600 hover:text-red-300"
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
              {history.length === 0 && (
                <p className="py-3 text-center text-xs text-slate-600">
                  No queries yet.
                </p>
              )}
            </div>
          </div>

          <div className="mt-auto flex items-center gap-2 text-xs text-slate-500">
            <span className={`h-2 w-2 rounded-full ${backendReady ? "bg-emerald" : "bg-amber-400"}`} />
            Neon PostgreSQL • {backendReady ? "Connected" : "Checking"}
          </div>
        </aside>

        <main className="min-w-0 flex-1">
          <header className="border-b border-border px-5 py-4 lg:px-8">
            <div className="flex items-center justify-between">
              <div className="text-xs text-slate-500">
                Dashboard <span className="mx-2">/</span> Analytics <span className="mx-2">/</span>
                <span className="text-slate-300">Natural Language Query</span>
              </div>
              <div className="flex items-center gap-2 text-xs text-slate-400">
                <span className="h-2 w-2 rounded-full bg-emerald" />
                FastMCP Agent • Ready
              </div>
            </div>
          </header>

          <div className="p-5 lg:p-8">
            <form
              onSubmit={(event) => {
                event.preventDefault();
                runQuery();
              }}
              className="flex items-center gap-3 rounded-2xl border border-border bg-panel p-2 shadow-2xl shadow-black/20"
            >
              <Sparkles size={18} className="ml-3 text-emerald" />
              <input
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                placeholder="Ask a question about your database..."
                className="min-w-0 flex-1 bg-transparent px-2 py-3 text-sm text-white outline-none placeholder:text-slate-600"
              />
              <button
                type="submit"
                disabled={loading || !question.trim()}
                className="flex items-center gap-2 rounded-xl bg-emerald px-4 py-2.5 text-sm font-semibold text-[#04130d] disabled:opacity-50"
              >
                {loading ? <Loader2 size={16} className="animate-spin" /> : <Play size={16} />}
                Run Query
              </button>
            </form>

            <div className="mt-6 grid gap-6 xl:grid-cols-[minmax(0,1fr)_330px]">
              <section className="overflow-hidden rounded-2xl border border-border bg-panel">
                <div className="flex border-b border-border px-4">
                  {([
                    ["table", "Data Table", Table2],
                    ["sql", "Generated SQL", Clipboard],
                    ["trace", "Pipeline Trace", Activity],
                  ] as const).map(([key, label, Icon]) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setActiveTab(key)}
                      className={`flex items-center gap-2 border-b-2 px-4 py-4 text-xs ${activeTab === key ? "border-emerald text-white" : "border-transparent text-slate-500"}`}
                    >
                      <Icon size={15} />
                      {label}
                    </button>
                  ))}
                </div>

                {loading ? (
                  <div className="space-y-3 p-6">
                    {[0, 1, 2, 3].map((item) => (
                      <div key={item} className="h-9 animate-pulse rounded-lg bg-slate-800/70" />
                    ))}
                  </div>
                ) : error ? (
                  <div className="p-8 text-sm text-red-300">
                    <p className="font-medium">Query failed</p>
                    <p className="mt-2 text-slate-500">{error}</p>
                  </div>
                ) : !result ? (
                  <div className="grid h-72 place-items-center text-center text-slate-600">
                    <div>
                      <Sparkles className="mx-auto mb-3 text-slate-700" />
                      <p className="text-sm">Run a query to see results.</p>
                    </div>
                  </div>
                ) : activeTab === "table" ? (
                  <div>
                    <DataTable result={result} />
                    <ResultDetails
                      result={result}
                      chartData={chartData}
                      copied={copied}
                      onCopy={copySql}
                    />
                  </div>
                ) : activeTab === "sql" ? (
                  <div className="relative p-6">
                    <button
                      type="button"
                      onClick={copySql}
                      className="absolute right-8 top-8 flex items-center gap-2 rounded-lg border border-border bg-canvas px-3 py-2 text-xs text-slate-400"
                    >
                      <Clipboard size={14} />
                      {copied ? "Copied" : "Copy"}
                    </button>
                    <pre className="overflow-x-auto rounded-xl bg-[#080b10] p-5 pt-14 text-sm leading-6 text-emerald-300">
                      {result.sql}
                    </pre>
                  </div>
                ) : (
                  <PipelineTrace result={result} useRetrieval={useRetrieval} />
                )}
              </section>

              <aside className="space-y-5">
                <Panel title="Execution Trace & Observability">
                  <p className="mb-2 text-[10px] font-semibold uppercase tracking-widest text-slate-500">
                    Retrieved Tables
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {result?.retrieved_tables.map((table) => (
                      <span key={table} className="rounded-full border border-indigo/30 bg-indigo/10 px-3 py-1 text-xs text-indigo-300">
                        {table}
                      </span>
                    )) || <span className="text-xs text-slate-600">No retrieval run yet</span>}
                  </div>
                </Panel>

                <Panel title="Metrics">
                  <div className="grid grid-cols-2 gap-3">
                    <Metric label="Latency" value={result ? formatLatency(result.latency_ms) : "—"} />
                    <Metric label="Tokens" value={result ? String(result.prompt_tokens) : "—"} />
                    <Metric label="Attempts" value={result ? `${result.attempts}/3` : "—"} />
                    <Metric
                      label="Valid SQL"
                      value={result?.valid_sql ? "Passed" : "—"}
                      accent={result?.valid_sql}
                    />
                  </div>
                </Panel>

                <PipelineTiming result={result} useRetrieval={useRetrieval} />

                {result?.trace_id && (
                  <div className="rounded-xl border border-border bg-panel px-3 py-2">
                    <span className="text-[10px] text-slate-600">Langfuse trace</span>
                    <code className="ml-2 text-[10px] text-slate-400">{result.trace_id}</code>
                  </div>
                )}
              </aside>
            </div>
          </div>
        </main>
      </div>
    </div>
  );
}

function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-border bg-panel p-5">
      <h2 className="mb-4 text-sm font-semibold text-white">{title}</h2>
      {children}
    </section>
  );
}

function Metric({
  label,
  value,
  accent,
}: {
  label: string;
  value: string;
  accent?: boolean;
}) {
  return (
    <div className="rounded-xl border border-border bg-canvas p-3">
      <p className="text-[10px] uppercase tracking-wider text-slate-500">{label}</p>
      <p className={`mt-1 text-sm font-semibold ${accent ? "text-emerald-300" : "text-slate-200"}`}>
        {value}
      </p>
    </div>
  );
}

function DataTable({ result }: { result: QueryResponse }) {
  return (
    <div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-border bg-canvas/50 text-xs text-slate-500">
            <tr>
              {result.columns.map((column) => (
                <th key={column} className="px-5 py-3 font-medium">{column}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.rows.map((row, rowIndex) => (
              <tr key={rowIndex} className="border-b border-border/70 text-slate-300">
                {row.map((value, columnIndex) => (
                  <td key={columnIndex} className="px-5 py-3">
                    {String(value)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="border-t border-border px-5 py-3 text-xs text-slate-500">
        {result.rows.length} rows • {formatLatency(result.latency_ms)} execution
      </div>
    </div>
  );
}

function ResultDetails({
  result,
  chartData,
  copied,
  onCopy,
}: {
  result: QueryResponse;
  chartData: { label: string; value: number }[];
  copied: boolean;
  onCopy: () => void;
}) {
  return (
    <div className="grid grid-cols-1 gap-4 border-t border-border p-4 lg:grid-cols-2">
      <ResultChart data={chartData} />
      <div className="space-y-4">
        <SqlPreviewCard sql={result.sql} copied={copied} onCopy={onCopy} />
        <QuickInsights result={result} />
      </div>
    </div>
  );
}

function ResultChart({ data }: { data: { label: string; value: number }[] }) {
  return (
    <Panel title="Result Chart">
      {data.length > 0 ? (
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} margin={{ top: 24, right: 8, left: -18, bottom: 0 }}>
              <CartesianGrid stroke="#1f2937" strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="label" tick={{ fill: "#64748b", fontSize: 10 }} />
              <YAxis tick={{ fill: "#64748b", fontSize: 10 }} />
              <Tooltip
                cursor={{ fill: "#11161d" }}
                contentStyle={{
                  background: "#0b0f14",
                  border: "1px solid #1f2937",
                  borderRadius: 8,
                }}
              />
              <Bar dataKey="value" fill="#10b981" radius={[4, 4, 0, 0]}>
                <LabelList
                  dataKey="value"
                  position="top"
                  fill="#94a3b8"
                  fontSize={10}
                />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      ) : (
        <p className="py-12 text-center text-xs text-slate-600">
          No label/numeric columns available for a chart.
        </p>
      )}
    </Panel>
  );
}

function SqlPreviewCard({
  sql,
  copied,
  onCopy,
}: {
  sql: string;
  copied: boolean;
  onCopy: () => void;
}) {
  return (
    <Panel title="SQL Preview">
      <div className="relative">
        <button
          type="button"
          onClick={onCopy}
          className="absolute right-2 top-2 flex items-center gap-1 rounded-md border border-border bg-canvas px-2 py-1 text-[10px] text-slate-400"
        >
          <Clipboard size={11} />
          {copied ? "Copied" : "Copy"}
        </button>
        <pre className="max-h-36 overflow-auto whitespace-pre-wrap rounded-lg bg-[#080b10] p-3 pt-9 text-xs leading-5 text-slate-300">
          {syntaxHighlight(sql)}
        </pre>
      </div>
    </Panel>
  );
}

function QuickInsights({ result }: { result: QueryResponse }) {
  // Calculate all stats client-side from returned rows so no extra LLM call is needed.
  const labelIndex = result.columns.findIndex(
    (column) => !/count|value|total|average|ratio|amount/i.test(column),
  );
  const numericColumns = result.columns
    .map((name, index) => ({
      name,
      index,
      values: result.rows
        .map((row, rowIndex) => ({
          rowIndex,
          value: Number(row[index]),
        }))
        .filter((item) => Number.isFinite(item.value)),
    }))
    .filter((column) => column.values.length > 0);

  if (numericColumns.length === 0) {
    return (
      <Panel title="Quick Insights">
        <p className="text-xs text-slate-600">No numeric columns in this result.</p>
      </Panel>
    );
  }

  const allValues = numericColumns.flatMap((column) =>
    column.values.map((item) => ({
      ...item,
      column: column.name,
      rowLabel:
        labelIndex >= 0
          ? String(result.rows[item.rowIndex][labelIndex])
          : `Row ${item.rowIndex + 1}`,
    })),
  );
  const highest = allValues.reduce((a, b) => (b.value > a.value ? b : a));
  const lowest = allValues.reduce((a, b) => (b.value < a.value ? b : a));
  const averages = numericColumns.map((column) => ({
    name: column.name,
    value:
      column.values.reduce((sum, item) => sum + item.value, 0) /
      column.values.length,
  }));

  return (
    <Panel title="Quick Insights">
      <div className="space-y-2 text-xs">
        <InsightRow
          label="Highest"
          value={`${highest.rowLabel}: ${highest.value} (${highest.column})`}
        />
        <InsightRow
          label="Lowest"
          value={`${lowest.rowLabel}: ${lowest.value} (${lowest.column})`}
        />
        {averages.map((average) => (
          <InsightRow
            key={average.name}
            label={`Avg ${average.name}`}
            value={average.value.toFixed(2)}
          />
        ))}
      </div>
    </Panel>
  );
}

function InsightRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-3 rounded-lg bg-canvas px-3 py-2">
      <span className="text-slate-500">{label}</span>
      <span className="text-right text-slate-300">{value}</span>
    </div>
  );
}

function PipelineTiming({
  result,
  useRetrieval,
}: {
  result: QueryResponse | null;
  useRetrieval: boolean;
}) {
  const total = result?.latency_ms || 0;
  const timings = result?.timings;
  const steps = [
    {
      label: "Schema Extraction",
      value: timings?.schema_extraction_ms ?? total * 0.15,
    },
    {
      label: "Hybrid Retrieval",
      value: useRetrieval ? timings?.hybrid_retrieval_ms ?? total * 0.1 : 0,
    },
    {
      label: "SQL Generation",
      value: timings?.sql_generation_ms ?? total * 0.55,
    },
    {
      label: "Validation & DB",
      value: timings?.validation_db_execution_ms ?? total * 0.2,
    },
  ];
  const maxValue = Math.max(...steps.map((step) => step.value), 1);

  return (
    <Panel title="Pipeline Timing">
      <div className="mb-3 flex items-center justify-between">
        <span className="text-[10px] text-slate-600">
          {timings ? "API timing" : "Estimated fallback"}
        </span>
        <span className="text-[10px] text-slate-500">{formatLatency(total)}</span>
      </div>
      <div className="space-y-3">
        {steps.map((step) => (
          <div key={step.label}>
            <div className="mb-1 flex justify-between text-[10px] text-slate-500">
              <span>{step.label}</span>
              <span>{formatLatency(step.value)}</span>
            </div>
            <div className="h-1.5 rounded-full bg-slate-800">
              <div
                className="h-full rounded-full bg-emerald"
                style={{ width: `${(step.value / maxValue) * 100}%` }}
              />
            </div>
          </div>
        ))}
      </div>
    </Panel>
  );
}

function PipelineTrace({
  result,
  useRetrieval,
}: {
  result: QueryResponse;
  useRetrieval: boolean;
}) {
  const steps = [
    ["Retrieval", useRetrieval ? `${result.retrieved_tables.length} tables selected` : "Full schema"],
    ["SQL generation", result.sql ? "SQL generated" : "No SQL"],
    ["Validation", result.valid_sql ? "Passed" : "Failed"],
    ["Attempts", `${result.attempts}/3`],
  ];
  return (
    <div className="space-y-3 p-6">
      {steps.map(([label, value], index) => (
        <div key={label} className="flex items-center gap-4 rounded-xl border border-border p-4">
          <div className="grid h-8 w-8 place-items-center rounded-full bg-emerald/10 text-emerald-300">
            {index === 3 ? <Activity size={16} /> : <CheckCircle2 size={16} />}
          </div>
          <div>
            <p className="text-sm text-white">{label}</p>
            <p className="text-xs text-slate-500">{value}</p>
          </div>
        </div>
      ))}
    </div>
  );
}
