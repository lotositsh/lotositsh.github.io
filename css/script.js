function copyCode(index) {
  // Get the code block by index
  var codeBlock = document.getElementsByClassName("code")[index - 1];

  // Highlight the code block
  codeBlock.style.backgroundColor = "#EAF2F8";
  setTimeout(function() {
    codeBlock.style.backgroundColor = "white";
  }, 500);

  // Copy the code to clipboard
  var range = document.createRange();
  range.selectNode(codeBlock);
  window.getSelection().removeAllRanges();
  window.getSelection().addRange(range);
  document.execCommand("copy");
  window.getSelection().removeAllRanges();
}

//scroll
window.addEventListener('scroll', function() {
  var up = document.querySelector('.scroll-to-top');
  if (!up) return; // кнопки "Up" нет на странице - ничего не делаем (раньше тут была ошибка в консоли)
  var scrollPosition = window.pageYOffset || document.documentElement.scrollTop;
  up.style.display = scrollPosition > 300 ? 'block' : 'none';
});

// ---------- хэштеги ----------
// 1) #теги в карточках (<p>#tag1 #tag2</p>) превращаются в ссылки на tags.html?tag=...
// 2) в верхнее меню добавляется пункт TAGS
// 3) подключается css/tags.css
// Пути считаются от места, где лежит сам script.js, поэтому работает и с вложенных страниц.
(function () {
  var cur = document.currentScript;
  var base = (cur && cur.src) ? new URL('../', cur.src) : new URL('./', location.href);
  var tagsPage = new URL('tags.html', base).href;
  var TAG_LINE = /^(?:#[^\s#]+\s*)+$/;

  if (!document.querySelector('link[href$="tags.css"]')) {
    var css = document.createElement('link');
    css.rel = 'stylesheet';
    css.href = new URL('css/tags.css', base).href;
    document.head.appendChild(css);
  }

  document.addEventListener('DOMContentLoaded', function () {
    // теги -> ссылки
    document.querySelectorAll('.card p').forEach(function (p) {
      if (p.querySelector('a')) return;
      var text = p.textContent.trim();
      if (!TAG_LINE.test(text)) return;
      p.textContent = '';
      p.classList.add('tags');
      text.match(/#[^\s#]+/g).forEach(function (t) {
        var name = t.slice(1).toLowerCase();
        var a = document.createElement('a');
        a.className = 'tag';
        a.href = tagsPage + '?tag=' + encodeURIComponent(name);
        a.textContent = '#' + name;
        p.appendChild(a);
        p.appendChild(document.createTextNode(' '));
      });
    });

    // пункт меню TAGS (перед CONTACT, а если его нет - перед SEARCH)
    var nav = document.querySelector('.topnav');
    if (nav && !nav.querySelector('a[href$="tags.html"]')) {
      var item = document.createElement('a');
      item.href = tagsPage;
      item.textContent = 'TAGS';
      var before = nav.querySelector('a[href$="about.html"]') || nav.querySelector('#searchLink');
      if (before) nav.insertBefore(item, before); else nav.appendChild(item);
    }
  });
})();
