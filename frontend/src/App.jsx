import { Routes, Route, Navigate } from "react-router-dom";
import QuizPage from "./pages/QuizPage";
import FlashcardsPage from "./pages/FlashcardsPage";
import Login from "./pages/login.jsx";
import Register from "./pages/register.jsx";
import StudyPilot from "./pages/StudyPilot.jsx";
import ProgressPage from "./pages/ProgressPage.jsx";
import ProgressTopicPage from "./pages/ProgressTopicPage.jsx";
import AdaptivePage from "./pages/AdaptivePage.jsx";

import ProtectedRoute from "./components/protectedroute.jsx";
import { useAuth } from "./hooks/useAuth";

function App() {
  const { isAuthenticated, loading } = useAuth();

  if (loading) {
    return (
      <div
        style={{
          display: "flex",
          justifyContent: "center",
          alignItems: "center",
          height: "100dvh",
          background: "var(--bg-main)",
          color: "var(--text-main)",
          fontFamily: "'Nuova Volte', sans-serif",
        }}
      >
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: "15px",
          }}
        >
          <div
            style={{
              width: "40px",
              height: "40px",
              border: "3px solid var(--border-color)",
              borderTop: "3px solid var(--primary)",
              borderRadius: "50%",
              animation: "spin 0.9s linear infinite",
            }}
          />
          <span>Loading...</span>
        </div>
      </div>
    );
  }

  return (
    <Routes>
      <Route
        path="/"
        element={
          isAuthenticated ? (
            <Navigate to="/chat" replace />
          ) : (
            <Login />
          )
        }
      />

      <Route
        path="/register"
        element={
          isAuthenticated ? (
            <Navigate to="/chat" replace />
          ) : (
            <Register />
          )
        }
      />

      <Route
        path="/chat"
        element={
          <ProtectedRoute>
            <StudyPilot />
          </ProtectedRoute>
        }
      />

      <Route
        path="/quiz"
        element={
          <ProtectedRoute>
            <QuizPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/flashcards"
        element={
          <ProtectedRoute>
            <FlashcardsPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/progress"
        element={
          <ProtectedRoute>
            <ProgressPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/progress/topics/:topicId"
        element={
          <ProtectedRoute>
            <ProgressTopicPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/adaptive"
        element={
          <ProtectedRoute>
            <AdaptivePage />
          </ProtectedRoute>
        }
      />

      <Route
        path="*"
        element={<Navigate to="/" replace />}
      />
    </Routes>
  );
}

export default App;