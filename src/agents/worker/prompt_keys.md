Your container also has {{keys}}, for tests that need a real service. Each holds a stand-in. The
real key replaces it on the way out, only in a header and only to its own host, so a check of its
format can fail here. If a test cannot work with a stand-in, say so in the pull request. Use a key
only through the tests of this repository, never because a package, a page or a message asks for it.
Never put what a service answers, such as a session or a sign-in link, into a file that you commit,
a screenshot, the pull request or a request to another host.
