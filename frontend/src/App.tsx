import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Analytics } from "./components/account/Analytics";
import { Shell } from "./components/shell/Shell";
import { BoardDemo } from "./pages/BoardDemo";
import { HomePage } from "./pages/HomePage";
import { PlayPage } from "./pages/PlayPage";
import { PuzzlesPage } from "./pages/PuzzlesPage";
import { ContrastPage } from "./pages/ContrastPage";
import { OpeningsPage } from "./pages/OpeningsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { CoachPage } from "./pages/CoachPage";
import { LearnPage } from "./pages/LearnPage";
import { LessonPage } from "./pages/LessonPage";
import { LearnReviewPage } from "./pages/LearnReviewPage";
import { GamesPage } from "./pages/GamesPage";
import { InsightsPage } from "./pages/InsightsPage";
import { EndgamesPage } from "./pages/EndgamesPage";
import { VisionPage } from "./pages/VisionPage";
import { AnalysisPage } from "./pages/AnalysisPage";
import { ReviewGamePage } from "./pages/ReviewGamePage";
import { ReviewPage } from "./pages/ReviewPage";
import { SparringPage } from "./pages/SparringPage";
import { CapsulePage } from "./pages/CapsulePage";
import { LadderPage } from "./pages/LadderPage";
import { OddsPage } from "./pages/OddsPage";
import { StudyPlanPage } from "./pages/StudyPlanPage";
import "./styles/base.css";
import "./styles/pages.css";

export default function App() {
  return (
    <BrowserRouter>
      <Analytics />
      <Routes>
        <Route path="/dev/board" element={<BoardDemo />} />
        <Route element={<Shell />}>
          <Route path="/" element={<HomePage />} />
          <Route path="/play" element={<PlayPage />} />
          <Route path="/play/:gameId" element={<PlayPage />} />
          <Route path="/ladder" element={<LadderPage />} />
          <Route path="/odds" element={<OddsPage />} />
          <Route path="/puzzles" element={<PuzzlesPage />} />
          <Route path="/puzzles/contrast" element={<ContrastPage />} />
          <Route path="/learn" element={<LearnPage />} />
          <Route path="/learn/review" element={<LearnReviewPage />} />
          <Route path="/learn/:lessonId" element={<LessonPage />} />
          <Route path="/plan" element={<StudyPlanPage />} />
          <Route path="/plan/:planId" element={<StudyPlanPage />} />
          <Route path="/openings" element={<OpeningsPage />} />
          <Route path="/openings/courses/:courseId" element={<OpeningsPage />} />
          <Route path="/games" element={<GamesPage />} />
          <Route path="/games/:gameId" element={<GamesPage />} />
          <Route path="/insights" element={<InsightsPage />} />
          <Route path="/endgames" element={<EndgamesPage />} />
          <Route path="/vision" element={<VisionPage />} />
          <Route path="/analysis" element={<AnalysisPage />} />
          <Route path="/review" element={<ReviewPage />} />
          <Route path="/review/:gameId" element={<ReviewGamePage />} />
          <Route path="/sparring" element={<SparringPage />} />
          <Route path="/capsules" element={<CapsulePage />} />
          <Route path="/coach" element={<CoachPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
