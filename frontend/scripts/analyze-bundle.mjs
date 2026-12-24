#!/usr/bin/env node
/**
 * Analyze built frontend/dist assets (raw and gzip sizes) for Phase 5 Epic 6 (#219).
 *
 * Usage:
 *   node scripts/analyze-bundle.mjs [--dist dist] [--json]
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { extname, join, relative, resolve } from "node:path";
import { gzipSync } from "node:zlib";

function walkFiles(dir) {
    const entries = readdirSync(dir, { withFileTypes: true });
    const files = [];
    for (const entry of entries) {
        const fullPath = join(dir, entry.name);
        if (entry.isDirectory()) {
            files.push(...walkFiles(fullPath));
        } else if (entry.isFile()) {
            files.push(fullPath);
        }
    }
    return files;
}

function classifyAsset(relPath) {
    const ext = extname(relPath).toLowerCase();
    if (ext === ".js" || ext === ".mjs") {
        if (/^assets\/index-[^/]+\.js$/.test(relPath)) return "entry-js";
        if (relPath.includes("vendor") || relPath.includes("three")) return "vendor-js";
        return "chunk-js";
    }
    if (ext === ".css") return "css";
    if (ext === ".html") return "html";
    if (ext === ".jpg" || ext === ".jpeg" || ext === ".png" || ext === ".webp") return "image";
    if (ext === ".svg") return "svg";
    return "other";
}

function formatKb(bytes) {
    return `${(bytes / 1024).toFixed(2)} kB`;
}

function parseArgs(argv) {
    let distDir = "dist";
    let asJson = false;
    for (let i = 0; i < argv.length; i += 1) {
        if (argv[i] === "--dist" && argv[i + 1]) {
            distDir = argv[i + 1];
            i += 1;
        } else if (argv[i] === "--json") {
            asJson = true;
        }
    }
    return { distDir: resolve(process.cwd(), distDir), asJson };
}

export function analyzeDist(distDir) {
    const files = walkFiles(distDir);
    const assets = files.map((filePath) => {
        const relPath = relative(distDir, filePath).replaceAll("\\", "/");
        const content = readFileSync(filePath);
        const rawBytes = statSync(filePath).size;
        const gzipBytes = gzipSync(content, { level: 9 }).length;
        return {
            path: relPath,
            category: classifyAsset(relPath),
            rawBytes,
            gzipBytes,
        };
    });

    assets.sort((a, b) => b.rawBytes - a.rawBytes);

    const totals = {
        rawBytes: 0,
        gzipBytes: 0,
        jsRawBytes: 0,
        jsGzipBytes: 0,
        entryJsRawBytes: 0,
        entryJsGzipBytes: 0,
        cssRawBytes: 0,
        cssGzipBytes: 0,
        imageRawBytes: 0,
    };

    for (const asset of assets) {
        totals.rawBytes += asset.rawBytes;
        totals.gzipBytes += asset.gzipBytes;
        if (asset.category.endsWith("-js")) {
            totals.jsRawBytes += asset.rawBytes;
            totals.jsGzipBytes += asset.gzipBytes;
        }
        if (asset.category === "entry-js") {
            totals.entryJsRawBytes += asset.rawBytes;
            totals.entryJsGzipBytes += asset.gzipBytes;
        }
        if (asset.category === "css") {
            totals.cssRawBytes += asset.rawBytes;
            totals.cssGzipBytes += asset.gzipBytes;
        }
        if (asset.category === "image") {
            totals.imageRawBytes += asset.rawBytes;
        }
    }

    return { distDir, assetCount: assets.length, totals, assets };
}

const isMain = import.meta.url === `file://${process.argv[1]}`;
if (isMain) {
    const { distDir, asJson } = parseArgs(process.argv.slice(2));
    const report = analyzeDist(distDir);
    if (asJson) {
        console.log(JSON.stringify(report, null, 2));
    } else {
        console.log("Frontend Bundle Analysis");
        console.log("========================");
        for (const asset of report.assets) {
            console.log(
                `${asset.category.padEnd(10)} ${asset.path.padEnd(42)} raw=${formatKb(asset.rawBytes).padStart(10)}  gzip=${formatKb(asset.gzipBytes).padStart(10)}`,
            );
        }
        console.log("------------------------");
        console.log(
            `TOTAL (${report.assetCount} files): raw=${formatKb(report.totals.rawBytes)}, gzip=${formatKb(report.totals.gzipBytes)}`,
        );
        console.log(
            `JS total: raw=${formatKb(report.totals.jsRawBytes)}, gzip=${formatKb(report.totals.jsGzipBytes)} | Entry JS: raw=${formatKb(report.totals.entryJsRawBytes)}, gzip=${formatKb(report.totals.entryJsGzipBytes)}`,
        );
        console.log(
            `CSS total: raw=${formatKb(report.totals.cssRawBytes)}, gzip=${formatKb(report.totals.cssGzipBytes)} | Images raw=${formatKb(report.totals.imageRawBytes)}`,
        );
    }
}
