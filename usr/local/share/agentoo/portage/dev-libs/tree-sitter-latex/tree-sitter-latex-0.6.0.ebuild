# Copyright 2026 agentoo contributors
# Distributed under the terms of the GNU General Public License v2

# Bump: check https://github.com/latex-lsp/tree-sitter-latex/releases, verify
# whether src/parser.c and bindings/c/tree-sitter-latex.h are still omitted
# from the tag archive, and refresh Manifest with ebuild ... manifest.

EAPI=8

inherit tree-sitter-grammar

DESCRIPTION="LaTeX grammar for Tree-sitter"
HOMEPAGE="https://github.com/latex-lsp/tree-sitter-latex"
SRC_URI="https://github.com/latex-lsp/${PN}/archive/v${PV}.tar.gz -> ${P}.tar.gz"

LICENSE="MIT"
SLOT="0"
KEYWORDS="~amd64 ~arm64"

BDEPEND+=" >=dev-util/tree-sitter-cli-0.25"

DOCS=( CHANGELOG.md README.md )

src_prepare() {
	tree-sitter-grammar_src_prepare

	# Upstream tag archives omit generated parser C sources and bindings/c/*.h.
	# Generate from the shipped src/grammar.json so no JS runtime is required.
	if [[ ! -f src/parser.c ]]; then
		edo tree-sitter generate src/grammar.json
	fi
	if [[ ! -f bindings/c/${PN}.h ]]; then
		cp bindings/swift/TreeSitterLatex/latex.h "bindings/c/${PN}.h" || die
	fi
}

src_install() {
	tree-sitter-grammar_src_install
	einstalldocs

	# Expose the parser on Neovim's system site runtimepath; queries stay user-owned.
	dosym -r "/usr/$(get_libdir)/lib${PN}$(get_libname)" /usr/share/nvim/site/parser/latex.so
}

pkg_postinst() {
	elog "Neovim parser symlink installed at /usr/share/nvim/site/parser/latex.so."
	elog "Upstream tree-sitter-latex does not ship query files; place queries under"
	elog "~/.config/nvim/queries/latex/ and register the tex/plaintex filetypes:"
	elog "  vim.treesitter.language.register('latex', { 'tex', 'plaintex' })"
}
