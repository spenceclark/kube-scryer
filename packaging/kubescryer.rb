class Kubescryer < Formula
  include Language::Python::Virtualenv

  desc "Ask about your Kubernetes cluster and get an interactive visual answer"
  homepage "https://github.com/spenceclark/kube-scryer"
  url "https://files.pythonhosted.org/packages/source/k/kubescryer/kubescryer-@VERSION@.tar.gz"
  sha256 "@SHA256@"
  license "Apache-2.0"

  depends_on "uv" => :build
  depends_on "python@3.14"

  # Compiled Python packages have no room for the longer paths Homebrew would write into them.
  preserve_rpath

  def install
    virtualenv_create(libexec, "python3.14")
    ENV["UV_PROJECT_ENVIRONMENT"] = libexec
    ENV["UV_PYTHON_DOWNLOADS"] = "never"
    ENV["UV_CACHE_DIR"] = buildpath/"uv-cache"
    # The versions in the package's uv.lock, each checked against its sha256.
    system "uv", "sync", "--frozen", "--no-dev", "--no-editable"
    bin.install_symlink libexec/"bin/kubescryer"
  end

  test do
    assert_match "clusters", shell_output("#{bin}/kubescryer --help")
  end
end
