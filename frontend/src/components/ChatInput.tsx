import React, { useState, useRef, useEffect } from 'react';
import { /* Paperclip, */ Mic, ArrowRight, Loader2, Brain, Globe } from 'lucide-react';

type SpeechRecognitionConstructor = new () => SpeechRecognitionInstance;

interface SpeechRecognitionInstance {
    continuous: boolean;
    interimResults: boolean;
    lang: string;
    onstart: (() => void) | null;
    onresult: ((event: SpeechRecognitionEventLike) => void) | null;
    onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
    onend: (() => void) | null;
    start: () => void;
    stop: () => void;
}

interface SpeechRecognitionAlternativeLike {
    transcript: string;
}

interface SpeechRecognitionResultLike {
    isFinal: boolean;
    0: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike {
    resultIndex: number;
    results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionErrorEventLike {
    error: string;
}

declare global {
    interface Window {
        SpeechRecognition?: SpeechRecognitionConstructor;
        webkitSpeechRecognition?: SpeechRecognitionConstructor;
    }
}

interface ChatInputProps {
    onSendMessage: (message: string) => void;
    isLoading: boolean;
    value?: string;
    onChange?: (value: string) => void;

    // Options
    summaryStyle?: 'short_summary' | 'long_summary' | 'step_by_step';
    setSummaryStyle?: (style: 'short_summary' | 'long_summary' | 'step_by_step') => void;
    agentModeEnabled?: boolean;
    setAgentModeEnabled?: (enabled: boolean) => void;
    showReasoningTrace?: boolean;
    setShowReasoningTrace?: (show: boolean) => void;
    webSearchMode?: 'off' | 'auto' | 'on';
    setWebSearchMode?: (mode: 'off' | 'auto' | 'on') => void;
    sourceObjectKey?: string | null;
}

export function ChatInput({
    onSendMessage, isLoading, value = '', onChange,
    summaryStyle, setSummaryStyle,
    agentModeEnabled, setAgentModeEnabled,
    showReasoningTrace, setShowReasoningTrace,
    webSearchMode, setWebSearchMode,
    sourceObjectKey
}: ChatInputProps) {
    const AUTO_STOP_DELAY_MS = 2000;
    const [inputValue, setInputValue] = useState(value);
    const [isListening, setIsListening] = useState(false);
    const [voiceError, setVoiceError] = useState<string | null>(null);
    const recognitionRef = useRef<SpeechRecognitionInstance | null>(null);
    const silenceTimeoutRef = useRef<number | null>(null);
    const textareaRef = useRef<HTMLTextAreaElement>(null);

    useEffect(() => {
        setInputValue(value);
    }, [value]);

    useEffect(() => {
        return () => {
            recognitionRef.current?.stop();
            if (silenceTimeoutRef.current !== null) {
                window.clearTimeout(silenceTimeoutRef.current);
            }
        };
    }, []);

    const clearSilenceTimeout = () => {
        if (silenceTimeoutRef.current !== null) {
            window.clearTimeout(silenceTimeoutRef.current);
            silenceTimeoutRef.current = null;
        }
    };

    const scheduleAutoStop = () => {
        clearSilenceTimeout();
        silenceTimeoutRef.current = window.setTimeout(() => {
            recognitionRef.current?.stop();
        }, AUTO_STOP_DELAY_MS);
    };

    const adjustHeight = () => {
        const textarea = textareaRef.current;
        if (textarea) {
            textarea.style.height = 'auto';
            textarea.style.height = `${Math.min(textarea.scrollHeight, 120)}px`;
        }
    };

    const handleInputChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
        setInputValue(e.target.value);
        if (onChange) {
            onChange(e.target.value);
        }
        adjustHeight();
    };

    const handleSend = () => {
        if (inputValue.trim() && !isLoading) {
            recognitionRef.current?.stop();
            onSendMessage(inputValue.trim());
            setInputValue('');
            if (onChange) onChange('');
            if (textareaRef.current) {
                textareaRef.current.style.height = 'auto';
            }
        }
    };

    const handleVoiceInput = () => {
        if (isLoading) return;

        if (isListening) {
            clearSilenceTimeout();
            recognitionRef.current?.stop();
            return;
        }

        setVoiceError(null);

        const SpeechRecognitionApi = (
            window.SpeechRecognition ||
            window.webkitSpeechRecognition
        ) as SpeechRecognitionConstructor | undefined;

        if (!SpeechRecognitionApi) {
            setVoiceError('Voice typing is not supported in this browser.');
            return;
        }

        navigator.mediaDevices?.getUserMedia({ audio: true })
            .then((stream) => {
                stream.getTracks().forEach(track => track.stop());

                const recognition = new SpeechRecognitionApi();
                recognition.continuous = true;
                recognition.interimResults = true;
                recognition.lang = 'en-US';

                recognition.onstart = () => {
                    setIsListening(true);
                    setVoiceError(null);
                    scheduleAutoStop();
                };

                recognition.onresult = (event) => {
                    let transcript = '';

                    for (let i = event.resultIndex; i < event.results.length; i += 1) {
                        transcript += event.results[i][0].transcript;
                    }

                    const nextValue = transcript.trimStart();
                    setInputValue(nextValue);
                    onChange?.(nextValue);

                    requestAnimationFrame(() => {
                        adjustHeight();
                        textareaRef.current?.focus();
                    });

                    scheduleAutoStop();
                };

                recognition.onerror = (event) => {
                    setIsListening(false);
                    clearSilenceTimeout();
                    if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
                        setVoiceError('Microphone access is blocked. Allow microphone permission in your browser settings.');
                        return;
                    }
                    setVoiceError('Voice typing failed to start.');
                };

                recognition.onend = () => {
                    setIsListening(false);
                    clearSilenceTimeout();
                    recognitionRef.current = null;
                };

                recognitionRef.current = recognition;
                recognition.start();
            })
            .catch(() => {
                setIsListening(false);
                clearSilenceTimeout();
                setVoiceError('Microphone access is blocked. Allow microphone permission in your browser settings.');
            });
    };

    const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            handleSend();
        }
    };

    const showOptions = setSummaryStyle && setAgentModeEnabled && setWebSearchMode;

    const styleOptions = [
        { value: 'short_summary', label: 'Short' },
        { value: 'long_summary', label: 'Detailed' },
        { value: 'step_by_step', label: 'Step-by-Step' },
    ] as const;

    const webModes = ['off', 'auto', 'on'] as const;
    const nextWebMode = webSearchMode ? webModes[(webModes.indexOf(webSearchMode) + 1) % webModes.length] : 'auto';

    return (
        <div className="absolute bottom-0 left-0 w-full pt-20 pb-6 px-4 z-10 bg-gradient-to-t from-gray-50 via-gray-50/90 to-transparent flex flex-col items-center">
            <div className="w-full max-w-3xl">
                {/* Unified Input Container */}
                <div className="flex flex-col bg-white rounded-2xl shadow-[0_4px_24px_rgba(0,0,0,0.08)] border border-gray-200 transition-all duration-200 focus-within:border-gray-300 focus-within:shadow-[0_4px_28px_rgba(0,0,0,0.11)]">

                    {/* Textarea */}
                    <textarea
                        ref={textareaRef}
                        value={inputValue}
                        onChange={handleInputChange}
                        onKeyDown={handleKeyDown}
                        placeholder={sourceObjectKey ? 'Chat about your file...' : 'Message Dubai Assistant...'}
                        className="w-full max-h-[150px] bg-transparent border-none outline-none focus:outline-none focus:ring-0 resize-none px-4 pt-4 pb-2 text-[15px] text-gray-800 placeholder:text-gray-400 leading-relaxed scrollbar-thin scrollbar-thumb-gray-200"
                        rows={1}
                    />

                    {voiceError && (
                        <p className="px-4 pb-1 text-xs font-medium text-red-500">{voiceError}</p>
                    )}

                    {/* Bottom action row */}
                    <div className="flex items-center justify-between px-3 pb-3 pt-1 gap-2">

                        {/* Left: icon buttons */}
                        <div className="flex items-center gap-1">
                            {/* <button
                                className="w-8 h-8 flex items-center justify-center text-gray-400 hover:text-gray-700 hover:bg-gray-100 rounded-lg transition-colors"
                                disabled={isLoading}
                                title="Attach file"
                            >
                                <Paperclip size={16} />
                            </button> */}
                            <button
                                onClick={handleVoiceInput}
                                className={`w-8 h-8 flex items-center justify-center rounded-lg transition-colors ${isListening
                                    ? 'text-red-500 bg-red-50'
                                    : 'text-gray-400 hover:text-gray-700 hover:bg-gray-100'
                                    }`}
                                disabled={isLoading}
                                title={isListening ? 'Stop recording' : 'Voice input'}
                            >
                                <Mic size={16} />
                            </button>
                        </div>

                        {/* Centre: style chips + web toggle */}
                        {showOptions && (
                            <div className="flex items-center gap-1.5 flex-wrap">
                                {/* Style chips */}
                                <div className="flex items-center gap-1 bg-gray-100 rounded-lg p-0.5">
                                    {styleOptions.map(opt => (
                                        <button
                                            key={opt.value}
                                            onClick={() => setSummaryStyle!(opt.value)}
                                            className={`px-2.5 py-1 rounded-md text-xs font-medium transition-all duration-150 ${summaryStyle === opt.value
                                                ? 'bg-white text-gray-900 shadow-sm'
                                                : 'text-gray-500 hover:text-gray-700'
                                                }`}
                                        >
                                            {opt.label}
                                        </button>
                                    ))}
                                </div>

                                {/* Web toggle */}
                                <button
                                    onClick={() => setWebSearchMode!(nextWebMode)}
                                    className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium transition-all duration-150 ${webSearchMode === 'off'
                                        ? 'text-gray-400 hover:text-gray-600 hover:bg-gray-100'
                                        : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                                        }`}
                                    title={`Web search: ${webSearchMode}`}
                                >
                                    <Globe size={13} />
                                    <span className="capitalize">{webSearchMode}</span>
                                </button>

                                {/* Agent toggle */}
                                {setAgentModeEnabled && (
                                    <button
                                        onClick={() => {
                                            const willBeEnabled = !agentModeEnabled;
                                            setAgentModeEnabled(willBeEnabled);
                                            if (willBeEnabled && setShowReasoningTrace) setShowReasoningTrace(true);
                                        }}
                                        disabled={isLoading}
                                        className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium transition-all duration-150 ${agentModeEnabled
                                            ? 'bg-indigo-50 text-indigo-700 border border-indigo-200'
                                            : 'text-gray-400 hover:text-gray-600 hover:bg-gray-100'
                                            }`}
                                        title="Agent mode"
                                    >
                                        <Brain size={13} />
                                        <span>Agent</span>
                                    </button>
                                )}
                            </div>
                        )}

                        {/* Right: send */}
                        <button
                            onClick={handleSend}
                            disabled={!inputValue.trim() || isLoading}
                            className={`w-8 h-8 rounded-lg flex items-center justify-center transition-all duration-150 shrink-0 ${inputValue.trim() && !isLoading
                                ? 'bg-slate-900 text-white hover:bg-slate-700 cursor-pointer'
                                : 'bg-gray-100 text-gray-400 cursor-not-allowed'
                                }`}
                        >
                            {isLoading ? <Loader2 size={16} className="animate-spin" /> : <ArrowRight size={16} />}
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
}
