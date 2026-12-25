import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
    plugins: [react()],
    build: {
        target: "es2022",
        cssCodeSplit: true,
        chunkSizeWarningLimit: 560,
        rolldownOptions: {
            output: {
                codeSplitting: {
                    groups: [
                        {
                            name: "three-vendor",
                            test: /node_modules[\\/]three[\\/]/,
                            priority: 20,
                        },
                        {
                            name: "react-vendor",
                            test: /node_modules[\\/](react|react-dom|scheduler|zustand)[\\/]/,
                            priority: 15,
                        },
                    ],
                },
            },
        },
    },
    test: {
        exclude: [
            "**/node_modules/**",
            "**/dist/**",
            "tests/visual/**",
            "tests/e2e/**",
            // Playwright's accessibility scans, run by `npm run test:a11y`.
            "tests/a11y/**",
        ],
    },
});
