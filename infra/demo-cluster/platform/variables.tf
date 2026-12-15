variable "cluster_name" {
  type    = string
  default = "scryer-demo"
}

# Turn off to test KubeScryer's "metrics unavailable" path, or if DOKS already serves
# v1beta1.metrics.k8s.io itself.
variable "enable_metrics_server" {
  type    = bool
  default = true
}

# Where `demo up` and KubeScryer find the read-only identity. Gitignored (*.kubeconfig).
variable "readonly_kubeconfig_path" {
  type    = string
  default = "../scryer-readonly.kubeconfig"
}
