import React, { useState, useRef, useCallback, useEffect } from 'react';
import {
  Upload, FileText, CheckCircle2, Loader2, AlertCircle,
  MessageSquare, Trash2, RefreshCw, X
} from 'lucide-react';

interface UploadedFile {
  filename: string;
  source_object_key: string;
  bucket: string;
  size_bytes: number;
  last_modified: string | null;
  ready_to_chat: boolean;
  embedded_rows: number;
  ingestion_status: string;
  ingestion_error: string | null;
}

interface FileUploadViewProps {
  onChatAboutFile: (sourceObjectKey: string, filename: string) => void;
  compact?: boolean;
}

const API = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '');

function getToken() {
  return localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
}

function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function StatusBadge({ status, ready }: { status: string; ready: boolean }) {
  if (ready) {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-emerald-100 text-emerald-700">
        <CheckCircle2 size={11} /> Ready
      </span>
    );
  }
  if (status === 'failed') {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-red-100 text-red-700">
        <AlertCircle size={11} /> Failed
      </span>
    );
  }
  if (status === 'not_started') {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-600">
        <Loader2 size={11} className="animate-spin" /> Queued
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-amber-100 text-amber-700">
      <Loader2 size={11} className="animate-spin" /> Processing
    </span>
  );
}

export function FileUploadView({ onChatAboutFile, compact }: FileUploadViewProps) {
  const [files, setFiles] = useState<UploadedFile[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadSuccess, setUploadSuccess] = useState<string | null>(null);
  const [loadingList, setLoadingList] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const pollingRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const fetchFiles = useCallback(async () => {
    const token = getToken();
    try {
      const res = await fetch(`${API}/files/list`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (res.ok) {
        const data = await res.json();
        setFiles(data.files || []);
      }
    } catch (e) {
      console.error('Failed to load files', e);
    }
  }, []);

  // Initial load
  useEffect(() => {
    setLoadingList(true);
    fetchFiles().finally(() => setLoadingList(false));
  }, [fetchFiles]);

  // Poll while any file is still processing
  useEffect(() => {
    const hasProcessing = files.some(f => !f.ready_to_chat && f.ingestion_status !== 'failed');
    if (hasProcessing && !pollingRef.current) {
      pollingRef.current = setInterval(fetchFiles, 4000);
    } else if (!hasProcessing && pollingRef.current) {
      clearInterval(pollingRef.current);
      pollingRef.current = null;
    }
    return () => {
      if (pollingRef.current) { clearInterval(pollingRef.current); pollingRef.current = null; }
    };
  }, [files, fetchFiles]);

  const uploadFile = useCallback(async (file: File) => {
    if (!file.name.toLowerCase().endsWith('.csv')) {
      setUploadError('Only CSV files are supported.');
      return;
    }
    setUploadError(null);
    setUploadSuccess(null);
    setUploading(true);
    const token = getToken();
    const formData = new FormData();
    formData.append('file', file);
    try {
      const res = await fetch(`${API}/files/upload`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: formData,
      });
      const data = await res.json();
      if (!res.ok) {
        setUploadError(data.detail || 'Upload failed.');
      } else {
        setUploadSuccess(`"${data.filename}" uploaded! Ingestion started — it will be ready to chat soon.`);
        fetchFiles();
      }
    } catch (e: any) {
      setUploadError(e.message || 'Upload failed.');
    } finally {
      setUploading(false);
    }
  }, [fetchFiles]);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) uploadFile(file);
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files[0];
    if (file) uploadFile(file);
  }, [uploadFile]);

  const handleDragOver = (e: React.DragEvent) => { e.preventDefault(); setIsDragging(true); };
  const handleDragLeave = () => setIsDragging(false);

  const p = compact ? 'p-4' : 'p-8';
  const dropZonePadding = compact ? 'p-6' : 'p-10';

  return (
    <div className={`flex-1 overflow-y-auto ${p} ${compact ? '' : 'max-w-3xl mx-auto'} w-full`}>
      {!compact && (
        <div className="mb-8">
          <h1 className="text-2xl font-bold text-gray-900 mb-1">File Chat</h1>
          <p className="text-gray-500 text-sm">
            Upload a CSV file to chat specifically about its data. Your AI assistant will answer questions
            scoped only to that file.
          </p>
        </div>
      )}

      {/* Drop zone */}
      <div
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onClick={() => fileInputRef.current?.click()}
        className={`border-2 border-dashed rounded-2xl ${dropZonePadding} flex flex-col items-center gap-3 cursor-pointer transition-all
          ${isDragging ? 'border-indigo-500 bg-indigo-50' : 'border-gray-300 bg-gray-50 hover:border-indigo-400 hover:bg-indigo-50/50'}`}
      >
        <input
          ref={fileInputRef}
          type="file"
          accept=".csv"
          className="hidden"
          onChange={handleFileChange}
        />
        {uploading ? (
          <Loader2 size={36} className="text-indigo-500 animate-spin" />
        ) : (
          <Upload size={36} className={isDragging ? 'text-indigo-500' : 'text-gray-400'} />
        )}
        <div className="text-center">
          <p className="font-semibold text-gray-700">
            {uploading ? 'Uploading...' : 'Drop your CSV here or click to browse'}
          </p>
          <p className="text-sm text-gray-400 mt-1">Only CSV files are supported</p>
        </div>
      </div>

      {/* Upload feedback */}
      {uploadError && (
        <div className="mt-3 flex items-center gap-2 px-4 py-3 bg-red-50 border border-red-200 rounded-xl text-red-700 text-sm">
          <AlertCircle size={16} className="shrink-0" />
          <span>{uploadError}</span>
          <button onClick={() => setUploadError(null)} className="ml-auto"><X size={14} /></button>
        </div>
      )}
      {uploadSuccess && (
        <div className="mt-3 flex items-center gap-2 px-4 py-3 bg-emerald-50 border border-emerald-200 rounded-xl text-emerald-700 text-sm">
          <CheckCircle2 size={16} className="shrink-0" />
          <span>{uploadSuccess}</span>
          <button onClick={() => setUploadSuccess(null)} className="ml-auto"><X size={14} /></button>
        </div>
      )}

      {/* Files list */}
      <div className={compact ? 'mt-4' : 'mt-8'}>
        <div className="flex items-center justify-between mb-4">
          <h2 className="font-semibold text-gray-800">Your Uploaded Files</h2>
          <button
            onClick={() => { setLoadingList(true); fetchFiles().finally(() => setLoadingList(false)); }}
            className="flex items-center gap-1.5 text-xs text-gray-500 hover:text-indigo-600 transition-colors"
          >
            <RefreshCw size={13} className={loadingList ? 'animate-spin' : ''} />
            Refresh
          </button>
        </div>

        {loadingList && files.length === 0 ? (
          <div className="flex items-center justify-center py-12 text-gray-400">
            <Loader2 size={20} className="animate-spin mr-2" /> Loading files...
          </div>
        ) : files.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-12 text-gray-400 gap-2">
            <FileText size={32} />
            <p className="text-sm">No files uploaded yet.</p>
          </div>
        ) : (
          <div className="space-y-3">
            {files.map(file => (
              <div
                key={file.source_object_key}
                className="bg-white border border-gray-200 rounded-xl p-4 flex items-center gap-4 hover:border-indigo-200 hover:shadow-sm transition-all"
              >
                <div className="w-10 h-10 rounded-lg bg-indigo-50 flex items-center justify-center shrink-0">
                  <FileText size={20} className="text-indigo-500" />
                </div>
                <div className="flex-1 min-w-0">
                  <p className="font-medium text-gray-800 truncate">{file.filename}</p>
                  <div className="flex items-center gap-3 mt-0.5 flex-wrap">
                    <span className="text-xs text-gray-400">{formatBytes(file.size_bytes)}</span>
                    {file.embedded_rows > 0 && (
                      <span className="text-xs text-gray-400">{file.embedded_rows.toLocaleString()} rows indexed</span>
                    )}
                    {file.last_modified && (
                      <span className="text-xs text-gray-400">
                        {new Date(file.last_modified).toLocaleDateString()}
                      </span>
                    )}
                  </div>
                  {file.ingestion_error && (
                    <p className="text-xs text-red-500 mt-1 truncate">{file.ingestion_error}</p>
                  )}
                </div>
                <div className="flex items-center gap-3 shrink-0">
                  <StatusBadge status={file.ingestion_status} ready={file.ready_to_chat} />
                  {file.ready_to_chat && (
                    <button
                      onClick={() => onChatAboutFile(file.source_object_key, file.filename)}
                      className="flex items-center gap-1.5 px-3 py-1.5 bg-indigo-600 text-white rounded-lg text-xs font-semibold hover:bg-indigo-700 transition-colors"
                    >
                      <MessageSquare size={13} />
                      Chat
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
