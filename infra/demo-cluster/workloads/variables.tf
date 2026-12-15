variable "cluster_name" {
  type    = string
  default = "scryer-demo"
}

# Switches every deliberate fault off as a group: k8s/chaos/* plus the HPA, CronJob and quota
# faults that live in shop and batch (see chaos.tf).
variable "enable_chaos" {
  type    = bool
  default = true
}
