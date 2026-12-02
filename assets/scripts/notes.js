/* global md */
(function () {
    "use strict";

    var NOTE_REL = "./assets/data/notes.md";

    function escapeHtml(s) {
        return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
            return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
        });
    }

    function parseNotes(text) {
        var out = [];
        var parts = String(text || "").split("<!-- note|");
        for (var i = 1; i < parts.length; i++) {
            var seg = parts[i];
            var end = seg.indexOf("-->");
            if (end < 0) continue;
            var meta = seg.slice(0, end).trim().split("|");
            var body = seg.slice(end + 3).trim();
            out.push({ date: (meta[0] || "").trim(), type: (meta[1] || "随笔").trim(), body: body });
        }
        return out;
    }

    function renderFeed(root, notes) {
        var nav = (typeof window.blogNavBar === "function") ? window.blogNavBar("notes") : "";
        if (!notes.length) {
            root.innerHTML = nav + '<h2 class="blog-h2"><i class="fa-solid fa-bolt"></i> 动态</h2><p class="blog-empty">还没有碎片，去 editor.html 写一条吧~</p>';
            return;
        }
        var items = notes.map(function (n) {
            var html = (typeof md !== "undefined" && md.render) ? md.render(n.body) : "<p>" + escapeHtml(n.body) + "</p>";
            return (
                '<li class="note-item">' +
                '<div class="note-meta"><span class="note-date">' + escapeHtml(n.date) + "</span>" +
                '<span class="note-tag">' + escapeHtml(n.type) + "</span></div>" +
                '<div class="note-body">' + html + "</div>" +
                "</li>"
            );
        }).join("");
        root.innerHTML =
            nav +
            '<h2 class="blog-h2"><i class="fa-solid fa-bolt"></i> 动态</h2>' +
            '<p class="blog-sub">日常碎片：今日学到、踩坑、跑分数据。攒够了再扩写成文章。</p>' +
            '<ul class="note-list">' + items + "</ul>";
    }

    window.renderNotesFeed = function (root) {
        return fetch(NOTE_REL).then(function (res) {
            if (!res.ok) throw new Error("动态读取失败 (HTTP " + res.status + ")");
            return res.text();
        }).then(function (text) {
            renderFeed(root, parseNotes(text));
        });
    };
})();
