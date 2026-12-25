package utils

import (
	"strings"
	"testing"
	"time"

	batchv1 "k8s.io/api/batch/v1"
	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/watch"
	"k8s.io/client-go/kubernetes/fake"
	k8stesting "k8s.io/client-go/testing"
)

const testNamespace = "test"

func newJob(name string, conditions ...batchv1.JobCondition) *batchv1.Job {
	return &batchv1.Job{
		ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: testNamespace, Labels: map[string]string{"app": name}},
		Status:     batchv1.JobStatus{Conditions: conditions},
	}
}

// newWatchedClientset returns a clientset whose Job watch is fed by the returned watcher.
// The race-free watcher ignores events sent after WaitForJobCompletion stopped it.
func newWatchedClientset() (*fake.Clientset, *watch.RaceFreeFakeWatcher) {
	clientset := fake.NewClientset()
	watcher := watch.NewRaceFreeFake()
	clientset.PrependWatchReactor("jobs", func(action k8stesting.Action) (bool, watch.Interface, error) {
		return true, watcher, nil
	})
	return clientset, watcher
}

func waitForTestJob(clientset *fake.Clientset, timeout time.Duration) (time.Duration, error) {
	start := time.Now()
	err := WaitForJobCompletion(clientset, testNamespace, "client", timeout, metav1.ListOptions{LabelSelector: "app=client"})
	return time.Since(start), err
}

func TestWaitForJobCompletionComplete(t *testing.T) {
	clientset, watcher := newWatchedClientset()
	watcher.Add(newJob("client"))
	watcher.Modify(newJob("client", batchv1.JobCondition{Type: batchv1.JobComplete, Status: corev1.ConditionTrue}))

	if _, err := waitForTestJob(clientset, 5*time.Second); err != nil {
		t.Fatalf("expected a completed job to return nil, got %v", err)
	}
}

func TestWaitForJobCompletionFailedFast(t *testing.T) {
	clientset, watcher := newWatchedClientset()
	watcher.Add(newJob("client"))
	// a failed Job never gets a CompletionTime, only a Failed condition
	watcher.Modify(newJob("client",
		batchv1.JobCondition{Type: batchv1.JobFailureTarget, Status: corev1.ConditionTrue, Reason: "BackoffLimitExceeded"},
		batchv1.JobCondition{Type: batchv1.JobFailed, Status: corev1.ConditionTrue, Reason: "BackoffLimitExceeded", Message: "Job has reached the specified backoff limit"},
	))

	elapsed, err := waitForTestJob(clientset, 5*time.Second)
	if err == nil || !strings.Contains(err.Error(), "BackoffLimitExceeded") {
		t.Fatalf("expected an error naming BackoffLimitExceeded, got %v", err)
	}
	if elapsed > time.Second {
		t.Fatalf("expected a failed job to be reported at once, took %v", elapsed)
	}
}

func TestWaitForJobCompletionIgnoresOtherJobs(t *testing.T) {
	clientset, watcher := newWatchedClientset()
	watcher.Modify(newJob("other", batchv1.JobCondition{Type: batchv1.JobFailed, Status: corev1.ConditionTrue}))
	watcher.Modify(newJob("client", batchv1.JobCondition{Type: batchv1.JobComplete, Status: corev1.ConditionTrue}))

	if _, err := waitForTestJob(clientset, 5*time.Second); err != nil {
		t.Fatalf("expected the other job to be ignored, got %v", err)
	}
}

func TestWaitForJobCompletionTotalTimeout(t *testing.T) {
	clientset, watcher := newWatchedClientset()
	stop := make(chan struct{})
	defer close(stop)
	// keep sending non-terminal events: they must not push the deadline back
	go func() {
		ticker := time.NewTicker(50 * time.Millisecond)
		defer ticker.Stop()
		for {
			select {
			case <-stop:
				return
			case <-ticker.C:
				watcher.Modify(newJob("client"))
			}
		}
	}()

	timeout := 500 * time.Millisecond
	elapsed, err := waitForTestJob(clientset, timeout)
	if err == nil || !strings.Contains(err.Error(), "timeout") {
		t.Fatalf("expected a timeout error, got %v", err)
	}
	if elapsed > timeout+time.Second {
		t.Fatalf("expected the timeout after %v in total, took %v", timeout, elapsed)
	}
}

func TestWaitForJobCompletionWatchClosed(t *testing.T) {
	clientset, watcher := newWatchedClientset()
	watcher.Add(newJob("client"))
	watcher.Stop()

	_, err := waitForTestJob(clientset, 5*time.Second)
	if err == nil || !strings.Contains(err.Error(), "closed") {
		t.Fatalf("expected an error for a closed watch, got %v", err)
	}
}

func TestWaitForJobCompletionWatchError(t *testing.T) {
	clientset, watcher := newWatchedClientset()
	watcher.Error(&metav1.Status{Status: metav1.StatusFailure, Message: "too old resource version", Code: 410})

	_, err := waitForTestJob(clientset, 5*time.Second)
	if err == nil || !strings.Contains(err.Error(), "too old resource version") {
		t.Fatalf("expected the watch error to be returned, got %v", err)
	}
}

func TestDescribeJob(t *testing.T) {
	job := newJob("client", batchv1.JobCondition{Type: batchv1.JobFailed, Status: corev1.ConditionTrue, Reason: "BackoffLimitExceeded"})
	job.Status.Failed = 1
	pod := &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{Name: "client-abcde", Namespace: testNamespace, Labels: map[string]string{batchv1.JobNameLabel: "client"}},
		Status: corev1.PodStatus{
			Phase: corev1.PodFailed,
			ContainerStatuses: []corev1.ContainerStatus{{
				Name:  "client",
				State: corev1.ContainerState{Terminated: &corev1.ContainerStateTerminated{ExitCode: 1, Reason: "Error"}},
			}},
		},
	}
	otherPod := &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{Name: "unrelated", Namespace: testNamespace, Labels: map[string]string{batchv1.JobNameLabel: "other"}},
	}
	clientset := fake.NewClientset([]runtime.Object{job, pod, otherPod}...)

	report := DescribeJob(clientset, testNamespace, "client")
	for _, want := range []string{"failed=1", "condition Failed=True reason=BackoffLimitExceeded", "pod client-abcde: phase=Failed", "exitCode=1", "logs:"} {
		if !strings.Contains(report, want) {
			t.Errorf("expected the report to contain %q, got:\n%s", want, report)
		}
	}
	if strings.Contains(report, "unrelated") {
		t.Errorf("expected pods of other jobs to be left out, got:\n%s", report)
	}
}
