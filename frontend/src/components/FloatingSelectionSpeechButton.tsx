import React, { useEffect, useState } from 'react';
import { Square, Volume2 } from 'lucide-react';

interface FloatingSelectionSpeechButtonProps {
    containerSelector: string;
}

interface ButtonPosition {
    top: number;
    left: number;
}

function getSelectionState(containerSelector: string): { text: string; position: ButtonPosition | null } {
    const selection = window.getSelection();
    if (!selection || selection.rangeCount === 0 || selection.isCollapsed) {
        return { text: '', position: null };
    }

    const text = selection.toString().trim();
    if (!text) {
        return { text: '', position: null };
    }

    const range = selection.getRangeAt(0);
    const ancestor = range.commonAncestorContainer;
    const selectedNode = ancestor.nodeType === Node.TEXT_NODE ? ancestor.parentNode : ancestor;

    if (!(selectedNode instanceof Element) || !selectedNode.closest(containerSelector)) {
        return { text: '', position: null };
    }

    const rect = range.getBoundingClientRect();
    if (!rect.width && !rect.height) {
        return { text: '', position: null };
    }

    return {
        text,
        position: {
            top: window.scrollY + rect.top - 40,
            left: window.scrollX + rect.right - 18,
        },
    };
}

export function FloatingSelectionSpeechButton({ containerSelector }: FloatingSelectionSpeechButtonProps) {
    const [selectedText, setSelectedText] = useState('');
    const [position, setPosition] = useState<ButtonPosition | null>(null);
    const [isSpeaking, setIsSpeaking] = useState(false);

    useEffect(() => {
        const updateSelection = () => {
            const next = getSelectionState(containerSelector);
            setSelectedText(next.text);
            setPosition(next.position);
        };

        document.addEventListener('selectionchange', updateSelection);
        window.addEventListener('scroll', updateSelection, true);
        window.addEventListener('resize', updateSelection);

        return () => {
            document.removeEventListener('selectionchange', updateSelection);
            window.removeEventListener('scroll', updateSelection, true);
            window.removeEventListener('resize', updateSelection);
            window.speechSynthesis?.cancel();
        };
    }, [containerSelector]);

    if ((!selectedText || !position) && !isSpeaking) {
        return null;
    }

    const handleToggleSpeech = () => {
        if (!window.speechSynthesis) return;

        if (isSpeaking) {
            window.speechSynthesis.cancel();
            setIsSpeaking(false);
            return;
        }

        const currentText = selectedText || getSelectionState(containerSelector).text;
        if (!currentText) return;

        window.speechSynthesis.cancel();
        const utterance = new SpeechSynthesisUtterance(currentText);
        utterance.onend = () => setIsSpeaking(false);
        utterance.onerror = () => setIsSpeaking(false);
        setIsSpeaking(true);
        window.speechSynthesis.speak(utterance);
    };

    return (
        <button
            type="button"
            onClick={handleToggleSpeech}
            className={`fixed z-50 flex h-9 w-9 items-center justify-center rounded-full border shadow-lg transition-colors ${isSpeaking
                ? 'border-amber-200 bg-amber-50 text-amber-600 hover:bg-amber-100'
                : 'border-indigo-200 bg-white text-indigo-600 hover:bg-indigo-50'
                }`}
            style={{
                top: Math.max(position?.top ?? 0, 12),
                left: Math.max(position?.left ?? 0, 12),
            }}
            title={isSpeaking ? 'Stop reading selected text' : 'Read selected text'}
        >
            {isSpeaking ? <Square size={15} /> : <Volume2 size={15} />}
        </button>
    );
}
