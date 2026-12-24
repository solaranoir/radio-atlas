#!/usr/bin/env node
/**
 * Analyze built frontend/dist assets (raw and gzip sizes) and enforce budgets
 * defined in perf-budgets.json for Phase 5 Epic 6 (#219 / Story 6.2 #221).
 *
 * Usage:
 *   node scripts/analyze-bundle.mjs [--dist dist] [--json] [--check [perf-budgets.json]]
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

function kb(bytes) {
    return bytes / 1024;
}

function formatKb(bytes) {
    return `${kb(bytes).toFixed(2)} kB`;
}

function parseArgs(argv) {
    let distDir = "dist";
    let asJson = false;
    let checkBudgets = false;
    let budgetFile = "perf-budgets.json";

    for (let i = 0; i < argv.length; i += 1) {
        if (argv[i] === "--dist" && argv[i + 1]) {
            distDir = argv[i + 1];
            i += 1;
        } else if (argv[i] === "--json") {
            asJson = true;
        } else if (argv[i] === "--check") {
            checkBudgets = true;
            if (argv[i + 1] && !argv[i + 1].startsWith("--")) {
                budgetFile = argv[i + 1];
                i += 1;
            }
        }
    }

    return {
        distDir: resolve(process.cwd(), distDir),
        asJson,
        checkBudgets,
        budgetFile: resolve(process.cwd(), budgetFile),
    };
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
        threeVendorGzipBytes: 0,
        reactVendorGzipBytes: 0,
        cssRawBytes: 0,
        cssGzipBytes: 0,
        imageRawBytes: 0,
        earthTextureRawBytes: 0,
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
        if (asset.path.includes("three-vendor")) {
            totals.threeVendorGzipBytes += asset.gzipBytes;
        }
        if (asset.path.includes("react-vendor")) {
            totals.reactVendorGzipBytes += asset.gzipBytes;
        }
        if (asset.category === "css") {
            totals.cssRawBytes += asset.rawBytes;
            totals.cssGzipBytes += asset.gzipBytes;
        }
        if (asset.category === "image") {
            totals.imageRawBytes += asset.rawBytes;
        }
        if (asset.path === "textures/earth/earth-day.jpg") {
            totals.earthTextureRawBytes += asset.rawBytes;
        }
    }

    return { distDir, assetCount: assets.length, totals, assets };
}

export function evaluateDistBudgets(report, budgets) {
    const checks = [
        { metric: "entry_js_gzip_kb", actual: kb(report.totals.entryJsGzipBytes), budget: budgets.maxEntryJsGzipKb },
        { metric: "total_js_gzip_kb", actual: kb(report.totals.jsGzipBytes), budget: budgets.maxTotalJsGzipKb },
        { metric: "three_vendor_gzip_kb", actual: kb(report.totals.threeVendorGzipBytes), budget: budgets.maxThreeVendorGzipKb },
        { metric: "react_vendor_gzip_kb", actual: kb(report.totals.reactVendorGzipBytes), budget: budgets.maxReactVendorGzipKb },
        { metric: "css_gzip_kb", actual: kb(report.totals.cssGzipBytes), budget: budgets.maxCssGzipKb },
        { metric: "earth_texture_raw_kb", actual: kb(report.totals.earthTextureRawBytes), budget: budgets.maxEarthTextureRawKb },
        { metric: "total_dist_raw_kb", actual: kb(report.totals.rawBytes), budget: budgets.maxTotalDistRawKb },
        { metric: "total_dist_gzip_kb", actual: kb(report.totals.gzipBytes), budget: budgets.maxTotalDistGzipKb },
    ]
        .filter((item) => typeof item.budget === "number")
        .map((item) => ({
            ...item,
            actual: Number(item.actual.toFixed(2)),
            passed: item.actual <= item.budget,
        }));

    return {
        passed: checks.every((item) => item.passed),
        checks,
    };
}

const isMain = import.meta.url === `file://${process.argv[1]}`;
if (isMain) {
    const { distDir, asJson, checkBudgets, budgetFile } = parseArgs(process.argv.slice(2));
    const report = analyzeDist(distDir);
    const budgetEvaluation = checkBudgets
        ? evaluateDistBudgets(report, JSON.parse(readFileSync(budgetFile, "utf-8")))
        : null;

    if (asJson) {
        console.log(JSON.stringify({ ...report, budgetEvaluation }, null, 2));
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

        if (budgetEvaluation) {
            console.log("\nBudget Enforcement");
            console.log("------------------");
            for (const check of budgetEvaluation.checks) {
                const status = check.passed ? "PASS" : "FAIL";
                console.log(
                    `[${status}] ${check.metric.padEnd(22)} ${String(check.actual).padStart(8)} kB <= ${check.budget} kB`,
                );
            }
        }
    }

    if (budgetEvaluation && !budgetEvaluation.passed) {
        process.exitCode = 1;
    }
}
