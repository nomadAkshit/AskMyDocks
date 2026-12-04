"use client";

import { useRouter } from "next/navigation";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import {
  BookOpen,
  CheckCircle2,
  Clock,
  FileText,
  Loader2,
  LogOut,
  MessageSquare,
  Plus,
  Send,
  Trash2,
  Upload,
  XCircle,
} from "lucide-react";

import {
  clearToken,
  createConversation,
  deleteDocument,
  getConversation,
  getMe,
  getToken,
  listConversations,
  listDocuments,
  streamAskQuestion,
  uploadDocumentWithProgress,
} from "@/lib/api";
import type { Conversation, DocumentItem, Message, SourceCitation, User } from "@/lib/types";

export default function WorkspacePage() {
  const router = useRouter();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  const [user, setUser] = useState<User | null>(null);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeConvoId, setActiveConvoId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [activeSources, setActiveSources] = useState<SourceCitation[]>([]);

  const [question, setQuestion] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const loadInitialData = useCallback(async () => {
    try {
      const [me, docs, convos] = await Promise.all([
        getMe(),
        listDocuments(),
        listConversations(),
      ]);
      setUser(me);
      setDocuments(docs);
      setConversations(convos);
      if (convos.length > 0) {
        setActiveConvoId(convos[0].id);
      }
    } catch {
      clearToken();
      router.push("/login");
    }
  }, [router]);

  useEffect(() => {
    if (!getToken()) {
      router.push("/login");
      return;
    }
    void loadInitialData();
  }, [loadInitialData, router]);

  // Poll document statuses while any document is pending or processing
  useEffect(() => {
    const hasActive = documents.some(
      (d) => d.status === "pending" || d.status === "processing",
    );
    if (!hasActive) return;

    const timer = setInterval(async () => {
      try {
        const fresh = await listDocuments();
        setDocuments(fresh);
      } catch {
        // ignore transient polling errors
      }
    }, 2500);
    return () => clearInterval(timer);
  }, [documents]);

  // Load messages whenever active conversation changes
  useEffect(() => {
    if (!activeConvoId) {
      setMessages([]);
      setActiveSources([]);
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const detail = await getConversation(activeConvoId);
        if (cancelled) return;
        const msgs = detail.messages ?? [];
        setMessages(msgs);
        const lastWithSources = [...msgs]
          .reverse()
          .find((m) => m.role === "assistant" && m.sources && m.sources.length > 0);
        setActiveSources(lastWithSources?.sources ?? []);
      } catch (err) {
        if (!cancelled) {
          setErrorBanner(err instanceof Error ? err.message : "Failed to load conversation");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeConvoId]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  async function handleFileUpload(file: File | undefined) {
    if (!file) return;
    setErrorBanner(null);
    setUploadProgress(0);
    try {
      const created = await uploadDocumentWithProgress(file, setUploadProgress);
      setDocuments((prev) => [created, ...prev]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploadProgress(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  async function handleDeleteDoc(docId: string) {
    setErrorBanner(null);
    try {
      await deleteDocument(docId);
      setDocuments((prev) => prev.filter((d) => d.id !== docId));
      setSelectedDocIds((prev) => prev.filter((id) => id !== docId));
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to delete document");
    }
  }

  async function handleNewConversation() {
    setErrorBanner(null);
    try {
      const convo = await createConversation();
      setConversations((prev) => [convo, ...prev]);
      setActiveConvoId(convo.id);
      setMessages([]);
      setActiveSources([]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to create conversation");
    }
  }

  function toggleDocFilter(docId: string) {
    setSelectedDocIds((prev) =>
      prev.includes(docId) ? prev.filter((id) => id !== docId) : [...prev, docId],
    );
  }

  async function handleAsk(e: FormEvent) {
    e.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || streaming) return;

    setErrorBanner(null);
    let convoId = activeConvoId;
    if (!convoId) {
      try {
        const created = await createConversation();
        setConversations((prev) => [created, ...prev]);
        convoId = created.id;
        setActiveConvoId(created.id);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Failed to start conversation");
        return;
      }
    }

    const tempUserId = `temp-user-${Date.now()}`;
    const tempAssistantId = `temp-assistant-${Date.now()}`;

    setMessages((prev) => [
      ...prev,
      {
        id: tempUserId,
        conversation_id: convoId,
        role: "user",
        content: trimmed,
        sources: null,
        created_at: new Date().toISOString(),
      },
      {
        id: tempAssistantId,
        conversation_id: convoId,
        role: "assistant",
        content: "",
        sources: [],
        created_at: new Date().toISOString(),
      },
    ]);
    setQuestion("");
    setStreaming(true);

    try {
      await streamAskQuestion(
        convoId,
        trimmed,
        selectedDocIds.length > 0 ? selectedDocIds : null,
        {
          onSources: (sources) => {
            setActiveSources(sources);
            setMessages((prev) =>
              prev.map((m) => (m.id === tempAssistantId ? { ...m, sources } : m)),
            );
          },
          onToken: (text) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAssistantId ? { ...m, content: m.content + text } : m,
              ),
            );
          },
          onDone: (messageId, sources) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAssistantId ? { ...m, id: messageId, sources } : m,
              ),
            );
          },
          onError: (detail) => {
            setErrorBanner(detail);
          },
        },
      );
      const refreshed = await listConversations();
      setConversations(refreshed);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to stream response");
    } finally {
      setStreaming(false);
    }
  }

  function renderStatusBadge(doc: DocumentItem) {
    if (doc.status === "ready") {
      return (
        <span className="inline-flex items-center gap-1 text-[11px] text-emerald-400">
          <CheckCircle2 className="w-3 h-3" />
          Ready {doc.page_count ? `(${doc.page_count}p)` : ""}
        </span>
      );
    }
    if (doc.status === "failed") {
      return (
        <span
          title={doc.error_message ?? "Processing failed"}
          className="inline-flex items-center gap-1 text-[11px] text-red-400"
        >
          <XCircle className="w-3 h-3" />
          Failed
        </span>
      );
    }
    if (doc.status === "processing") {
      return (
        <span className="inline-flex items-center gap-1 text-[11px] text-amber-400">
          <Loader2 className="w-3 h-3 animate-spin" />
          Processing
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 text-[11px] text-gray-400">
        <Clock className="w-3 h-3" />
        Pending
      </span>
    );
  }

  return (
    <div className="flex h-screen bg-gray-950 text-gray-100 overflow-hidden">
      {/* Left Sidebar: Documents & Conversations */}
      <aside className="w-80 min-h-0 overflow-hidden border-r border-gray-800 bg-gray-900/60 flex flex-col">
        <div className="p-4 border-b border-gray-800 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <FileText className="w-5 h-5 text-indigo-400" />
            <span className="font-semibold text-white">AskMyDocs</span>
          </div>
          <button
            onClick={() => {
              clearToken();
              router.push("/login");
            }}
            title="Sign out"
            className="p-1.5 rounded-lg text-gray-400 hover:text-white hover:bg-gray-800"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </div>

        {/* Upload PDF */}
        <div className="p-4 border-b border-gray-800 space-y-2">
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.docx,.xlsx,.xlsm,.csv,.txt,.md,.json,.log"
            className="hidden"
            onChange={(e) => void handleFileUpload(e.target.files?.[0])}
          />
          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={uploadProgress !== null}
            className="w-full flex items-center justify-center gap-2 rounded-lg border border-dashed border-gray-700 hover:border-indigo-500 bg-gray-950/60 px-3 py-2.5 text-sm text-gray-200 transition"
          >
            <Upload className="w-4 h-4 text-indigo-400" />
            {uploadProgress !== null
              ? `Uploading ${uploadProgress}%`
              : "Upload File (PDF, Doc, Sheet, TXT)"}
          </button>

          {uploadProgress !== null && (
            <div className="w-full h-1.5 bg-gray-800 rounded-full overflow-hidden">
              <div
                className="h-full bg-indigo-500 transition-all"
                style={{ width: `${uploadProgress}%` }}
              />
            </div>
          )}
        </div>

        {/* Documents List */}
        <div className="p-3 border-b border-gray-800 max-h-64 overflow-y-auto">
          <div className="flex items-center justify-between px-1 mb-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-gray-400">
              Documents ({documents.length})
            </span>
            {selectedDocIds.length > 0 && (
              <button
                onClick={() => setSelectedDocIds([])}
                className="text-[11px] text-indigo-400 hover:text-indigo-300"
              >
                Clear filter
              </button>
            )}
          </div>
          {documents.length === 0 ? (
            <p className="text-xs text-gray-500 px-1">No PDFs uploaded yet.</p>
          ) : (
            <ul className="space-y-1.5">
              {documents.map((doc) => (
                <li
                  key={doc.id}
                  className="group flex items-start justify-between gap-2 rounded-lg bg-gray-950/50 border border-gray-800/80 px-2.5 py-2"
                >
                  <label className="flex items-start gap-2 min-w-0 cursor-pointer flex-1">
                    <input
                      type="checkbox"
                      checked={selectedDocIds.includes(doc.id)}
                      disabled={doc.status !== "ready"}
                      onChange={() => toggleDocFilter(doc.id)}
                      className="mt-1 rounded border-gray-700 bg-gray-900 text-indigo-500"
                    />
                    <div className="min-w-0">
                      <p className="text-xs font-medium text-gray-200 truncate">{doc.filename}</p>
                      {renderStatusBadge(doc)}
                      {doc.status === "failed" && doc.error_message && (
                        <p className="text-[11px] text-red-400/90 mt-0.5 line-clamp-2">
                          {doc.error_message}
                        </p>
                      )}
                    </div>
                  </label>
                  <button
                    onClick={() => void handleDeleteDoc(doc.id)}
                    title="Delete document"
                    className="p-1 text-gray-500 hover:text-red-400 opacity-70 group-hover:opacity-100"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Conversations List */}
        <div className="flex-1 p-3 overflow-y-auto flex flex-col">
          <div className="flex items-center justify-between px-1 mb-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-gray-400">
              Chats
            </span>
            <button
              onClick={() => void handleNewConversation()}
              className="inline-flex items-center gap-1 text-xs text-indigo-400 hover:text-indigo-300"
            >
              <Plus className="w-3.5 h-3.5" /> New
            </button>
          </div>
          <ul className="space-y-1 flex-1">
            {conversations.map((convo) => (
              <li key={convo.id}>
                <button
                  onClick={() => setActiveConvoId(convo.id)}
                  className={`w-full flex items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs transition ${
                    convo.id === activeConvoId
                      ? "bg-indigo-600/20 text-indigo-300 border border-indigo-500/30"
                      : "text-gray-300 hover:bg-gray-800/70"
                  }`}
                >
                  <MessageSquare className="w-3.5 h-3.5 shrink-0" />
                  <span className="truncate">{convo.title}</span>
                </button>
              </li>
            ))}
          </ul>
          {user && (
            <div className="pt-3 mt-2 border-t border-gray-800 text-[11px] text-gray-500 truncate px-1">
              Signed in as {user.email}
            </div>
          )}
        </div>
      </aside>

      {/* Center: Chat Stream */}
      <main className="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden">
        {errorBanner && (
          <div className="bg-red-500/10 border-b border-red-500/30 px-4 py-2 text-xs text-red-300 flex items-center justify-between">
            <span>{errorBanner}</span>
            <button onClick={() => setErrorBanner(null)} className="underline ml-4">
              Dismiss
            </button>
          </div>
        )}

        <div className="flex-1 overflow-y-auto p-6 space-y-5">
          {messages.length === 0 ? (
            <div className="h-full flex flex-col items-center justify-center text-center max-w-md mx-auto">
              <div className="p-3 rounded-2xl bg-indigo-500/10 text-indigo-400 mb-3">
                <BookOpen className="w-7 h-7" />
              </div>
              <h2 className="text-lg font-semibold text-white">Ask anything about your PDFs</h2>
              <p className="text-sm text-gray-400 mt-1">
                Upload a PDF in the sidebar, wait until it reaches Ready, and ask a question.
                Every answer is grounded in your documents with page citations.
              </p>
            </div>
          ) : (
            messages.map((msg) => (
              <div
                key={msg.id}
                onClick={() => {
                  if (msg.role === "assistant" && msg.sources) {
                    setActiveSources(msg.sources);
                  }
                }}
                className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
              >
                <div
                  className={`max-w-2xl rounded-2xl px-4 py-3 text-sm whitespace-pre-wrap leading-relaxed ${
                    msg.role === "user"
                      ? "bg-indigo-600 text-white"
                      : "bg-gray-900 border border-gray-800 text-gray-100 cursor-pointer hover:border-gray-700"
                  }`}
                >
                  {msg.content || (
                    <span className="inline-flex items-center gap-1.5 text-gray-400">
                      <Loader2 className="w-3.5 h-3.5 animate-spin" /> Thinking...
                    </span>
                  )}
                  {msg.role === "assistant" && msg.sources && msg.sources.length > 0 && (
                    <div className="mt-2 pt-2 border-t border-gray-800 text-[11px] text-indigo-400">
                      {msg.sources.length} cited source{msg.sources.length > 1 ? "s" : ""} (click to
                      inspect)
                    </div>
                  )}
                </div>
              </div>
            ))
          )}
          <div ref={messagesEndRef} />
        </div>

        <form onSubmit={handleAsk} className="p-4 border-t border-gray-800 bg-gray-900/40">
          <div className="max-w-3xl mx-auto flex gap-2">
            <input
              type="text"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder={
                selectedDocIds.length > 0
                  ? `Ask a question across ${selectedDocIds.length} selected document(s)...`
                  : "Ask a question across all ready documents..."
              }
              className="flex-1 rounded-xl border border-gray-700 bg-gray-950 px-4 py-3 text-sm text-white placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
            />
            <button
              type="submit"
              disabled={streaming || !question.trim()}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 px-4 py-3 text-sm font-medium text-white transition"
            >
              {streaming ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Send className="w-4 h-4" />
              )}
              Ask
            </button>
          </div>
        </form>
      </main>

      {/* Right Panel: Cited Sources */}
      <aside className="w-80 min-h-0 border-l border-gray-800 bg-gray-900/50 p-4 overflow-y-auto hidden lg:block">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-gray-400 mb-3">
          Cited Sources ({activeSources.length})
        </h3>
        {activeSources.length === 0 ? (
          <p className="text-xs text-gray-500">
            Citations for the latest or selected answer will appear here.
          </p>
        ) : (
          <div className="space-y-3">
            {activeSources.map((src, idx) => (
              <div
                key={`${src.document_id}-${src.page_number}-${idx}`}
                className="rounded-xl border border-gray-800 bg-gray-950/70 p-3 space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-indigo-400">
                    [Source {idx + 1}] Page {src.page_number}
                  </span>
                  <span className="text-[11px] text-gray-500">
                    {(src.score * 100).toFixed(0)}% match
                  </span>
                </div>
                <p className="text-xs font-medium text-gray-200 truncate">{src.document_name}</p>
                <p className="text-xs text-gray-400 leading-relaxed">{src.snippet}</p>
              </div>
            ))}
          </div>
        )}
      </aside>
    </div>
  );
}
