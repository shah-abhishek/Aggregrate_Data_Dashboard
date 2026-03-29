import React, { useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';

interface StructuredMarkdownMessageProps {
    text: string;
    codeRenderer?: React.ComponentType<any>;
}

interface ParsedSection {
    title: string;
    body: string;
}

const COLLAPSIBLE_HEADER_PATTERNS = [
    /^FINAL\s+VERDICT\s*:/i,
    /^BASE\s+CASE\s+RECOMMENDATION\s*:/i,
    /^BEAR\s+CASE\s+RECOMMENDATION\s*:/i,
    /^BULL\s+CASE\s+RECOMMENDATION\s*:/i,
    /^RATIONALE\s*:/i,
    /^SECTION\s+\d+\s*:/i,
];

function stripInlineSourceTags(text: string): string {
    return text.replace(/\s*\[Source\s+\d+\]/g, '');
}

function normalizeMarkdown(text: string): string {
    return stripInlineSourceTags(
        text
            .replace(/\\\[/g, '$$$$')
            .replace(/\\\]/g, '$$$$')
            .replace(/\\\(/g, '$$')
            .replace(/\\\)/g, '$$')
    );
}

function unwrapHeadingLine(line: string): string {
    const withoutHashes = line.trim().replace(/^#{1,6}\s*/, '').trim();

    if (
        (withoutHashes.startsWith('**') && withoutHashes.endsWith('**')) ||
        (withoutHashes.startsWith('__') && withoutHashes.endsWith('__'))
    ) {
        return withoutHashes.slice(2, -2).trim();
    }

    return withoutHashes;
}

function isUppercaseHeading(line: string): boolean {
    const trimmed = line.trim();
    if (!trimmed || trimmed.includes(':') || trimmed.length < 8) return false;

    const lettersOnly = trimmed.replace(/[^A-Za-z]/g, '');
    if (lettersOnly.length < 6) return false;

    return lettersOnly === lettersOnly.toUpperCase();
}

function parseStructuredSections(text: string): { intro: string; sections: ParsedSection[] } {
    const lines = text.split(/\r?\n/);
    const intro: string[] = [];
    const sections: ParsedSection[] = [];
    let currentSection: ParsedSection | null = null;

    for (const line of lines) {
        const normalizedLine = unwrapHeadingLine(line);

        if (
            COLLAPSIBLE_HEADER_PATTERNS.some(pattern => pattern.test(normalizedLine)) ||
            isUppercaseHeading(normalizedLine)
        ) {
            if (currentSection) {
                currentSection.body = currentSection.body.trim();
                sections.push(currentSection);
            }

            currentSection = {
                title: normalizedLine,
                body: '',
            };
            continue;
        }

        if (currentSection) {
            currentSection.body += `${line}\n`;
        } else {
            intro.push(line);
        }
    }

    if (currentSection) {
        currentSection.body = currentSection.body.trim();
        sections.push(currentSection);
    }

    return {
        intro: intro.join('\n').trim(),
        sections: sections.filter(section => section.title),
    };
}

function MarkdownContent({ text, codeRenderer }: { text: string; codeRenderer?: React.ComponentType<any> }) {
    return (
        <ReactMarkdown
            remarkPlugins={[remarkGfm, remarkMath]}
            rehypePlugins={[rehypeKatex]}
            components={{
                code: (codeRenderer ?? ((props: any) => <code className="bg-gray-100 text-gray-800 px-1.5 py-0.5 rounded text-sm font-mono" {...props} />)) as any,
                p: ({ node, ...props }) => <p className="mb-3 last:mb-0 break-words [overflow-wrap:anywhere] leading-relaxed" {...props} />,
                ul: ({ node, ...props }) => <ul className="list-disc pl-5 mb-3 space-y-1.5 text-gray-700" {...props} />,
                ol: ({ node, ...props }) => <ol className="list-decimal pl-5 mb-3 space-y-1.5 text-gray-700" {...props} />,
                li: ({ node, ...props }) => <li className="mb-1 leading-relaxed" {...props} />,
                h1: ({ node, ...props }) => <h1 className="text-xl font-bold mb-3 mt-5 text-gray-900 first:mt-0" {...props} />,
                h2: ({ node, ...props }) => <h2 className="text-lg font-bold mb-2 mt-4 text-gray-900 first:mt-0" {...props} />,
                h3: ({ node, ...props }) => <h3 className="text-sm font-bold mt-4 mb-2 text-gray-900 first:mt-0" {...props} />,
                a: ({ node, ...props }) => <a className="text-indigo-600 hover:text-indigo-800 hover:underline cursor-pointer transition-colors font-medium" target="_blank" rel="noopener noreferrer" {...props} />,
                table: ({ node, ...props }) => (
                    <div className="my-4 overflow-x-auto rounded-2xl border border-gray-200 bg-white">
                        <table className="min-w-full border-collapse text-sm text-left" {...props} />
                    </div>
                ),
                thead: ({ node, ...props }) => <thead className="bg-gray-50" {...props} />,
                tbody: ({ node, ...props }) => <tbody className="divide-y divide-gray-100" {...props} />,
                tr: ({ node, ...props }) => <tr className="align-top" {...props} />,
                th: ({ node, ...props }) => (
                    <th className="px-4 py-3 text-xs font-semibold uppercase tracking-wide text-gray-600 whitespace-nowrap" {...props} />
                ),
                td: ({ node, ...props }) => (
                    <td className="px-4 py-3 text-sm text-gray-700 whitespace-nowrap" {...props} />
                ),
                strong: ({ node, ...props }) => <strong className="font-semibold text-gray-900" {...props} />,
            }}
        >
            {normalizeMarkdown(text)}
        </ReactMarkdown>
    );
}

export function StructuredMarkdownMessage({ text, codeRenderer }: StructuredMarkdownMessageProps) {
    const { intro, sections } = parseStructuredSections(text);
    const [openSections, setOpenSections] = useState<Record<number, boolean>>({});

    if (sections.length === 0) {
        return <MarkdownContent text={text} codeRenderer={codeRenderer} />;
    }

    return (
        <div className="min-w-0 space-y-4 break-words [overflow-wrap:anywhere]">
            {intro ? <MarkdownContent text={intro} codeRenderer={codeRenderer} /> : null}

            <div className="border-t border-gray-300">
                {sections.map((section, index) => {
                    const isOpen = openSections[index] ?? true;

                    return (
                        <div key={`${section.title}-${index}`} className="border-b border-gray-300">
                            <button
                                type="button"
                                onClick={() => setOpenSections(current => ({ ...current, [index]: !isOpen }))}
                                className="flex w-full items-center justify-between gap-3 py-3 text-left"
                            >
                                <span className="text-[13px] font-medium uppercase tracking-[0.02em] text-gray-700">
                                    {section.title}
                                </span>
                                {isOpen ? <ChevronUp size={16} className="shrink-0 text-gray-500" /> : <ChevronDown size={16} className="shrink-0 text-gray-500" />}
                            </button>

                            {isOpen ? (
                                <div className="pb-4 text-gray-800">
                                    <MarkdownContent text={section.body} codeRenderer={codeRenderer} />
                                </div>
                            ) : null}
                        </div>
                    );
                })}
            </div>
        </div>
    );
}
